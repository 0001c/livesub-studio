using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace WasapiCapture
{
    internal static class Program
    {
        private const string VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback";
        private static readonly Guid IID_IAudioClient = new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2");
        private static readonly Guid IID_IAudioCaptureClient = new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317");
        private static readonly Guid IID_IAudioSessionManager2 = new Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F");
        private static readonly Guid CLSID_MMDeviceEnumerator = new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E");
        private static readonly Guid KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = new Guid("00000003-0000-0010-8000-00aa00389b71");
        private static readonly Guid KSDATAFORMAT_SUBTYPE_PCM = new Guid("00000001-0000-0010-8000-00aa00389b71");

        private const uint AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1;
        private const uint PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0;
        private const uint AUDCLNT_SHAREMODE_SHARED = 0;
        private const uint AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000;
        private const uint AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000;
        private const uint AUDCLNT_BUFFERFLAGS_SILENT = 0x00000002;
        private const ushort VT_BLOB = 65;
        private const ushort WAVE_FORMAT_PCM = 1;
        private const ushort WAVE_FORMAT_IEEE_FLOAT = 3;
        private const ushort WAVE_FORMAT_EXTENSIBLE = 0xFFFE;

        private static volatile bool _stopRequested = false;

        [MTAThread]
        static int Main(string[] args)
        {
            Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e)
            {
                e.Cancel = true;
                _stopRequested = true;
            };

            if (args.Length == 0)
            {
                PrintUsage();
                return 1;
            }

            try
            {
                string cmd = args[0].ToLowerInvariant();
                if (cmd == "--list-sessions")
                {
                    ListAudioSessions();
                    return 0;
                }
                else if (cmd == "--system")
                {
                    return CaptureSystemLoopback();
                }
                else if (cmd == "--pid" && args.Length >= 2)
                {
                    uint pid;
                    if (!uint.TryParse(args[1], out pid) || pid == 0)
                    {
                        EmitError("Invalid PID: " + args[1]);
                        return 2;
                    }
                    return CaptureProcessLoopback(pid);
                }
                else
                {
                    PrintUsage();
                    return 1;
                }
            }
            catch (Exception ex)
            {
                EmitError(ex.GetType().Name + ": " + ex.Message);
                return 3;
            }
        }

        private static void PrintUsage()
        {
            Console.Error.WriteLine("Usage:");
            Console.Error.WriteLine("  wasapi_capture.exe --list-sessions");
            Console.Error.WriteLine("  wasapi_capture.exe --pid <PID>");
            Console.Error.WriteLine("  wasapi_capture.exe --system");
        }

        private static void EmitJson(string json)
        {
            Console.Error.WriteLine(json);
            Console.Error.Flush();
        }

        private static void EmitError(string message)
        {
            EmitJson(string.Format("{{\"event\":\"error\",\"message\":\"{0}\"}}", EscapeJson(message)));
        }

        private static string EscapeJson(string s)
        {
            if (s == null) return "";
            return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n");
        }

        // ==================== List Active Audio Sessions ====================
        private static void ListAudioSessions()
        {
            IMMDeviceEnumerator enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator));
            IMMDevice device;
            int hr = enumerator.GetDefaultAudioEndpoint(0, 0, out device); // eRender, eConsole
            if (hr != 0 || device == null)
            {
                Console.WriteLine("[]");
                return;
            }

            object mgrObj;
            Guid iidMgr = IID_IAudioSessionManager2;
            hr = device.Activate(ref iidMgr, 0x17, IntPtr.Zero, out mgrObj);
            if (hr != 0 || mgrObj == null)
            {
                Console.WriteLine("[]");
                return;
            }

            IAudioSessionManager2 mgr = (IAudioSessionManager2)mgrObj;
            IAudioSessionEnumerator sessionEnum;
            hr = mgr.GetSessionEnumerator(out sessionEnum);
            if (hr != 0 || sessionEnum == null)
            {
                Console.WriteLine("[]");
                return;
            }

            int count;
            sessionEnum.GetCount(out count);
            var seen = new Dictionary<uint, int>();

            for (int i = 0; i < count; i++)
            {
                try
                {
                    IAudioSessionControl ctrl;
                    if (sessionEnum.GetSession(i, out ctrl) != 0 || ctrl == null) continue;
                    int state;
                    ctrl.GetState(out state); // 0=Inactive, 1=Active, 2=Expired
                    if (state == 2) continue;

                    IAudioSessionControl2 ctrl2 = ctrl as IAudioSessionControl2;
                    if (ctrl2 == null) continue;
                    uint pid;
                    if (ctrl2.GetProcessId(out pid) != 0 || pid == 0) continue;

                    int existing;
                    if (!seen.TryGetValue(pid, out existing) || state == 1)
                    {
                        seen[pid] = state;
                    }
                }
                catch { }
            }

            var sb = new StringBuilder();
            sb.Append("[");
            bool first = true;
            foreach (var kv in seen)
            {
                if (!first) sb.Append(",");
                first = false;
                string stateStr = kv.Value == 1 ? "active" : "inactive";
                sb.AppendFormat("{{\"pid\":{0},\"state\":\"{1}\"}}", kv.Key, stateStr);
            }
            sb.Append("]");
            Console.WriteLine(sb.ToString());
        }

        // ==================== Process Loopback Capture ====================
        private static int CaptureProcessLoopback(uint pid)
        {
            var activationParams = new AUDIOCLIENT_ACTIVATION_PARAMS
            {
                ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
                ProcessLoopbackParams = new AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
                {
                    TargetProcessId = pid,
                    ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
                }
            };

            IntPtr paramsPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(AUDIOCLIENT_ACTIVATION_PARAMS)));
            IntPtr propPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(PROPVARIANT_BLOB)));
            try
            {
                Marshal.StructureToPtr(activationParams, paramsPtr, false);
                var prop = new PROPVARIANT_BLOB
                {
                    vt = VT_BLOB,
                    wReserved1 = 0,
                    wReserved2 = 0,
                    wReserved3 = 0,
                    blob = new BLOB
                    {
                        cbSize = (uint)Marshal.SizeOf(typeof(AUDIOCLIENT_ACTIVATION_PARAMS)),
                        pBlobData = paramsPtr
                    }
                };
                Marshal.StructureToPtr(prop, propPtr, false);

                var handler = new CompletionHandler();
                Guid iid = IID_IAudioClient;
                IActivateAudioInterfaceAsyncOperation asyncOp;
                int hr = ActivateAudioInterfaceAsync(
                    VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
                    ref iid,
                    propPtr,
                    handler,
                    out asyncOp
                );

                if (hr != 0)
                {
                    EmitError(string.Format("ActivateAudioInterfaceAsync failed: 0x{0:X8}", hr));
                    return 10;
                }

                if (!handler.Wait(5000))
                {
                    EmitError("Timed out waiting for ActivateAudioInterfaceAsync");
                    return 11;
                }

                int activateHr;
                object activatedObj;
                handler.Operation.GetActivateResult(out activateHr, out activatedObj);
                if (activateHr != 0 || activatedObj == null)
                {
                    EmitError(string.Format("GetActivateResult failed: 0x{0:X8}", activateHr));
                    return 12;
                }

                IAudioClient audioClient = (IAudioClient)activatedObj;

                // Try 16kHz mono 16-bit PCM first, fallback to 48kHz stereo 16-bit PCM
                WAVEFORMATEX fmt = MakePcmFormat(16000, 1, 16);
                IntPtr fmtPtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(WAVEFORMATEX)));
                try
                {
                    Marshal.StructureToPtr(fmt, fmtPtr, false);
                    long bufferDuration = 2000000; // 200ms in 100ns units
                    hr = audioClient.Initialize(
                        AUDCLNT_SHAREMODE_SHARED,
                        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                        bufferDuration,
                        0,
                        fmtPtr,
                        IntPtr.Zero
                    );

                    if (hr != 0)
                    {
                        fmt = MakePcmFormat(48000, 2, 16);
                        Marshal.StructureToPtr(fmt, fmtPtr, false);
                        hr = audioClient.Initialize(
                            AUDCLNT_SHAREMODE_SHARED,
                            AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                            bufferDuration,
                            0,
                            fmtPtr,
                            IntPtr.Zero
                        );
                    }

                    if (hr != 0)
                    {
                        EmitError(string.Format("IAudioClient.Initialize (process loopback) failed: 0x{0:X8}", hr));
                        return 13;
                    }
                }
                finally
                {
                    Marshal.FreeHGlobal(fmtPtr);
                }

                return RunCaptureLoop(audioClient, fmt.nSamplesPerSec, fmt.nChannels, fmt.wBitsPerSample, false, "process", pid);
            }
            finally
            {
                Marshal.FreeHGlobal(propPtr);
                Marshal.FreeHGlobal(paramsPtr);
            }
        }

        // ==================== System Loopback Capture ====================
        private static int CaptureSystemLoopback()
        {
            IMMDeviceEnumerator enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator));
            IMMDevice device;
            int hr = enumerator.GetDefaultAudioEndpoint(0, 0, out device);
            if (hr != 0 || device == null)
            {
                EmitError(string.Format("GetDefaultAudioEndpoint failed: 0x{0:X8}", hr));
                return 20;
            }

            object clientObj;
            Guid iidClient = IID_IAudioClient;
            hr = device.Activate(ref iidClient, 0x17, IntPtr.Zero, out clientObj);
            if (hr != 0 || clientObj == null)
            {
                EmitError(string.Format("IMMDevice.Activate failed: 0x{0:X8}", hr));
                return 21;
            }

            IAudioClient audioClient = (IAudioClient)clientObj;
            IntPtr mixFmtPtr;
            hr = audioClient.GetMixFormat(out mixFmtPtr);
            if (hr != 0 || mixFmtPtr == IntPtr.Zero)
            {
                EmitError(string.Format("GetMixFormat failed: 0x{0:X8}", hr));
                return 22;
            }

            try
            {
                WAVEFORMATEX mixFmt = (WAVEFORMATEX)Marshal.PtrToStructure(mixFmtPtr, typeof(WAVEFORMATEX));
                bool isFloat = false;
                if (mixFmt.wFormatTag == WAVE_FORMAT_IEEE_FLOAT)
                {
                    isFloat = true;
                }
                else if (mixFmt.wFormatTag == WAVE_FORMAT_EXTENSIBLE && mixFmt.cbSize >= 22)
                {
                    WAVEFORMATEXTENSIBLE ext = (WAVEFORMATEXTENSIBLE)Marshal.PtrToStructure(mixFmtPtr, typeof(WAVEFORMATEXTENSIBLE));
                    isFloat = (ext.SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT);
                }

                long bufferDuration = 2000000; // 200ms
                hr = audioClient.Initialize(
                    AUDCLNT_SHAREMODE_SHARED,
                    AUDCLNT_STREAMFLAGS_LOOPBACK,
                    bufferDuration,
                    0,
                    mixFmtPtr,
                    IntPtr.Zero
                );
                if (hr != 0)
                {
                    EmitError(string.Format("IAudioClient.Initialize (system loopback) failed: 0x{0:X8}", hr));
                    return 23;
                }

                return RunCaptureLoop(audioClient, mixFmt.nSamplesPerSec, mixFmt.nChannels, mixFmt.wBitsPerSample, isFloat, "system", 0);
            }
            finally
            {
                Marshal.FreeCoTaskMem(mixFmtPtr);
            }
        }

        // ==================== Shared Capture Pump ====================
        private static int RunCaptureLoop(
            IAudioClient audioClient,
            uint sampleRate,
            ushort channels,
            ushort srcBitsPerSample,
            bool srcIsFloat,
            string mode,
            uint pid)
        {
            EventWaitHandle readyEvent = null;
            bool useEvent = (mode == "process");
            if (useEvent)
            {
                readyEvent = new EventWaitHandle(false, EventResetMode.AutoReset);
                int hrEvt = audioClient.SetEventHandle(readyEvent.SafeWaitHandle.DangerousGetHandle());
                if (hrEvt != 0)
                {
                    useEvent = false;
                }
            }

            object capObj;
            Guid iidCap = IID_IAudioCaptureClient;
            int hr = audioClient.GetService(ref iidCap, out capObj);
            if (hr != 0 || capObj == null)
            {
                EmitError(string.Format("GetService(IAudioCaptureClient) failed: 0x{0:X8}", hr));
                return 30;
            }
            IAudioCaptureClient captureClient = (IAudioCaptureClient)capObj;

            hr = audioClient.Start();
            if (hr != 0)
            {
                EmitError(string.Format("IAudioClient.Start failed: 0x{0:X8}", hr));
                return 31;
            }

            // Always output signed 16-bit PCM to stdout for uniform Python consumption
            EmitJson(string.Format(
                "{{\"event\":\"ready\",\"mode\":\"{0}\",\"pid\":{1},\"sample_rate\":{2},\"channels\":{3},\"bits\":16}}",
                mode, pid, sampleRate, channels
            ));

            Stream stdout = Console.OpenStandardOutput();
            int srcBlockAlign = (srcBitsPerSample / 8) * channels;
            int outBlockAlign = 2 * channels; // 16-bit PCM
            // 50ms silence chunk emitted when source is completely silent/idle so VAD keeps ticking cleanly
            int silenceFrames = (int)(sampleRate / 20);
            byte[] silenceBuf = new byte[silenceFrames * outBlockAlign];

            var sw = Stopwatch.StartNew();
            long lastAudioMs = sw.ElapsedMilliseconds;
            byte[] rawScratch = new byte[65536];
            byte[] outScratch = new byte[65536];

            // Monitor stdin closure in background so parent exit cleanly terminates helper
            Thread stdinWatch = new Thread(delegate()
            {
                try
                {
                    while (Console.In.Read() != -1) { }
                }
                catch { }
                _stopRequested = true;
            });
            stdinWatch.IsBackground = true;
            stdinWatch.Start();

            try
            {
                while (!_stopRequested)
                {
                    if (useEvent && readyEvent != null)
                    {
                        readyEvent.WaitOne(40);
                    }
                    else
                    {
                        Thread.Sleep(20);
                    }

                    bool gotPacket = false;
                    while (!_stopRequested)
                    {
                        uint packetLength;
                        hr = captureClient.GetNextPacketSize(out packetLength);
                        if (hr != 0 || packetLength == 0) break;

                        IntPtr dataPtr;
                        uint numFrames;
                        uint flags;
                        ulong devPos;
                        ulong qpcPos;
                        hr = captureClient.GetBuffer(out dataPtr, out numFrames, out flags, out devPos, out qpcPos);
                        if (hr != 0) break;

                        try
                        {
                            if (numFrames > 0)
                            {
                                gotPacket = true;
                                lastAudioMs = sw.ElapsedMilliseconds;
                                int outBytes = (int)numFrames * outBlockAlign;
                                if (outScratch.Length < outBytes) outScratch = new byte[outBytes];

                                if ((flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0 || dataPtr == IntPtr.Zero)
                                {
                                    Array.Clear(outScratch, 0, outBytes);
                                    stdout.Write(outScratch, 0, outBytes);
                                }
                                else if (!srcIsFloat && srcBitsPerSample == 16)
                                {
                                    Marshal.Copy(dataPtr, outScratch, 0, outBytes);
                                    stdout.Write(outScratch, 0, outBytes);
                                }
                                else if (srcIsFloat && srcBitsPerSample == 32)
                                {
                                    int srcBytes = (int)numFrames * srcBlockAlign;
                                    if (rawScratch.Length < srcBytes) rawScratch = new byte[srcBytes];
                                    Marshal.Copy(dataPtr, rawScratch, 0, srcBytes);

                                    int totalSamples = (int)numFrames * channels;
                                    for (int s = 0; s < totalSamples; s++)
                                    {
                                        float f = BitConverter.ToSingle(rawScratch, s * 4);
                                        if (f > 1.0f) f = 1.0f;
                                        else if (f < -1.0f) f = -1.0f;
                                        short v = (short)(f * 32767.0f);
                                        outScratch[s * 2] = (byte)(v & 0xFF);
                                        outScratch[s * 2 + 1] = (byte)((v >> 8) & 0xFF);
                                    }
                                    stdout.Write(outScratch, 0, outBytes);
                                }
                                else
                                {
                                    // Fallback: emit silence if exotic format
                                    Array.Clear(outScratch, 0, outBytes);
                                    stdout.Write(outScratch, 0, outBytes);
                                }
                            }
                        }
                        finally
                        {
                            captureClient.ReleaseBuffer(numFrames);
                        }
                    }

                    if (gotPacket)
                    {
                        stdout.Flush();
                    }
                    else if (sw.ElapsedMilliseconds - lastAudioMs >= 50)
                    {
                        stdout.Write(silenceBuf, 0, silenceBuf.Length);
                        stdout.Flush();
                        lastAudioMs = sw.ElapsedMilliseconds;
                    }
                }
            }
            catch (IOException)
            {
                // Broken pipe when parent closes stdout reader — clean exit
            }
            finally
            {
                try { audioClient.Stop(); } catch { }
                if (readyEvent != null) readyEvent.Dispose();
            }
            return 0;
        }

        private static WAVEFORMATEX MakePcmFormat(uint sampleRate, ushort channels, ushort bitsPerSample)
        {
            ushort blockAlign = (ushort)(channels * (bitsPerSample / 8));
            return new WAVEFORMATEX
            {
                wFormatTag = WAVE_FORMAT_PCM,
                nChannels = channels,
                nSamplesPerSec = sampleRate,
                nAvgBytesPerSec = sampleRate * blockAlign,
                nBlockAlign = blockAlign,
                wBitsPerSample = bitsPerSample,
                cbSize = 0
            };
        }

        // ==================== P/Invoke & COM Definitions ====================
        [DllImport("mmdevapi.dll", ExactSpelling = true, PreserveSig = true)]
        private static extern int ActivateAudioInterfaceAsync(
            [MarshalAs(UnmanagedType.LPWStr)] string deviceInterfacePath,
            [In] ref Guid riid,
            [In] IntPtr activationParams,
            [MarshalAs(UnmanagedType.Interface)] IActivateAudioInterfaceCompletionHandler completionHandler,
            [MarshalAs(UnmanagedType.Interface)] out IActivateAudioInterfaceAsyncOperation activationOperation
        );

        [StructLayout(LayoutKind.Sequential)]
        private struct AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
        {
            public uint TargetProcessId;
            public uint ProcessLoopbackMode;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct AUDIOCLIENT_ACTIVATION_PARAMS
        {
            public uint ActivationType;
            public AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS ProcessLoopbackParams;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct BLOB
        {
            public uint cbSize;
            public IntPtr pBlobData;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROPVARIANT_BLOB
        {
            public ushort vt;
            public ushort wReserved1;
            public ushort wReserved2;
            public ushort wReserved3;
            public BLOB blob;
        }

        [StructLayout(LayoutKind.Sequential, Pack = 1)]
        private struct WAVEFORMATEX
        {
            public ushort wFormatTag;
            public ushort nChannels;
            public uint nSamplesPerSec;
            public uint nAvgBytesPerSec;
            public ushort nBlockAlign;
            public ushort wBitsPerSample;
            public ushort cbSize;
        }

        [StructLayout(LayoutKind.Sequential, Pack = 1)]
        private struct WAVEFORMATEXTENSIBLE
        {
            public WAVEFORMATEX Format;
            public ushort wValidBitsPerSample;
            public uint dwChannelMask;
            public Guid SubFormat;
        }

        [ComImport, Guid("94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAgileObject { }

        [ComImport, Guid("41D949AB-9862-444A-80F6-C261334DA5EB"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IActivateAudioInterfaceCompletionHandler
        {
            [PreserveSig]
            int ActivateCompleted([MarshalAs(UnmanagedType.Interface)] IActivateAudioInterfaceAsyncOperation activateOperation);
        }

        [ComImport, Guid("72A22D78-CDE4-431D-B8CC-843A71199B6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IActivateAudioInterfaceAsyncOperation
        {
            [PreserveSig]
            int GetActivateResult(out int activateResult, [MarshalAs(UnmanagedType.IUnknown)] out object activatedInterface);
        }

        private class CompletionHandler : IActivateAudioInterfaceCompletionHandler, IAgileObject
        {
            private readonly ManualResetEventSlim _done = new ManualResetEventSlim(false);
            public IActivateAudioInterfaceAsyncOperation Operation { get; private set; }

            public int ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation)
            {
                Operation = activateOperation;
                _done.Set();
                return 0;
            }

            public bool Wait(int timeoutMs)
            {
                return _done.Wait(timeoutMs);
            }
        }

        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IMMDeviceEnumerator
        {
            int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IntPtr ppDevices);
            [PreserveSig]
            int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
        }

        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IMMDevice
        {
            [PreserveSig]
            int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        }

        [ComImport, Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioClient
        {
            [PreserveSig]
            int Initialize(uint shareMode, uint streamFlags, long hnsBufferDuration, long hnsPeriodicity, IntPtr pFormat, IntPtr audioSessionGuid);
            [PreserveSig]
            int GetBufferSize(out uint pNumBufferFrames);
            [PreserveSig]
            int GetStreamLatency(out long phnsLatency);
            [PreserveSig]
            int GetCurrentPadding(out uint pNumPaddingFrames);
            [PreserveSig]
            int IsFormatSupported(uint shareMode, IntPtr pFormat, out IntPtr ppClosestMatch);
            [PreserveSig]
            int GetMixFormat(out IntPtr ppDeviceFormat);
            [PreserveSig]
            int GetDevicePeriod(out long phnsDefaultDevicePeriod, out long phnsMinimumDevicePeriod);
            [PreserveSig]
            int Start();
            [PreserveSig]
            int Stop();
            [PreserveSig]
            int Reset();
            [PreserveSig]
            int SetEventHandle(IntPtr eventHandle);
            [PreserveSig]
            int GetService(ref Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object ppv);
        }

        [ComImport, Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioCaptureClient
        {
            [PreserveSig]
            int GetBuffer(out IntPtr ppData, out uint pNumFramesToRead, out uint pdwFlags, out ulong pu64DevicePosition, out ulong pu64QPCPosition);
            [PreserveSig]
            int ReleaseBuffer(uint numFramesRead);
            [PreserveSig]
            int GetNextPacketSize(out uint pNumFramesInNextPacket);
        }

        [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionManager2
        {
            // IAudioSessionManager methods
            int GetAudioSessionControl(IntPtr audioSessionGuid, uint streamFlags, out IntPtr sessionControl);
            int GetSimpleAudioVolume(IntPtr audioSessionGuid, uint streamFlags, out IntPtr audioVolume);
            // IAudioSessionManager2 methods
            [PreserveSig]
            int GetSessionEnumerator(out IAudioSessionEnumerator sessionEnum);
        }

        [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionEnumerator
        {
            [PreserveSig]
            int GetCount(out int sessionCount);
            [PreserveSig]
            int GetSession(int sessionCount, out IAudioSessionControl session);
        }

        [ComImport, Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionControl
        {
            [PreserveSig]
            int GetState(out int pRetVal);
            int GetDisplayName(out IntPtr pRetVal);
            int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string value, ref Guid eventContext);
            int GetIconPath(out IntPtr pRetVal);
            int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string value, ref Guid eventContext);
            int GetGroupingParam(out Guid pRetVal);
            int SetGroupingParam(ref Guid @override, ref Guid eventContext);
            int RegisterAudioSessionNotification(IntPtr newNotifications);
            int UnregisterAudioSessionNotification(IntPtr newNotifications);
        }

        [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionControl2
        {
            // IAudioSessionControl methods
            [PreserveSig]
            int GetState(out int pRetVal);
            int GetDisplayName(out IntPtr pRetVal);
            int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string value, ref Guid eventContext);
            int GetIconPath(out IntPtr pRetVal);
            int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string value, ref Guid eventContext);
            int GetGroupingParam(out Guid pRetVal);
            int SetGroupingParam(ref Guid @override, ref Guid eventContext);
            int RegisterAudioSessionNotification(IntPtr newNotifications);
            int UnregisterAudioSessionNotification(IntPtr newNotifications);
            // IAudioSessionControl2 methods
            int GetSessionIdentifier(out IntPtr pRetVal);
            int GetSessionInstanceIdentifier(out IntPtr pRetVal);
            [PreserveSig]
            int GetProcessId(out uint pRetVal);
            [PreserveSig]
            int IsSystemSoundsSession();
            [PreserveSig]
            int SetDuckingPreference(bool optOut);
        }
    }
}

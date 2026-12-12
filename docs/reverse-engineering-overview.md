# Reverse-engineering the Nothing X app: overview

## Brief overview

CMF Desk is a Windows app that replaces the phone app for a CMF (Nothing sub-brand) smartwatch. The watch talks over Bluetooth Low Energy using a protocol that nobody has published. The only place that protocol is spelled out is the official phone app, Nothing X, so we took that app apart and read how it talks to the watch.

The catch is that Nothing X is a Flutter app. Almost all of its logic is compiled Dart machine code, not ordinary Android Java. A normal Android decompiler (jadx) therefore only shows the thin Android shell. A general disassembler (Ghidra) shows raw ARM64 instructions with no function names. A Dart-specific tool (blutter) rebuilds the Dart class and function names, the constants and annotated assembly, which is what made the code readable. Ghidra and small helper scripts were then used to cross-check details blutter missed.

The analysis was static only: nothing was sent to the watch while mapping. The result is two protocol notes: one for watch-face transfer, one for Essential News and the voice assistant. They record the packet framing, the encryption, command IDs, payload layouts and a confidence level for each claim, plus a list of what is still unknown.

## Detailed overview

### 1. The problem

To add watch faces, Essential News and voice features, CMF Desk (Python FastAPI plus Bleak BLE) must send the exact byte sequences the watch expects. There is no public documentation. Two options exist: sniff live traffic, or read the app that produces it. Reading the app is repeatable, safe (no packets reach the watch) and shows the full state machine, not just the cases one happens to trigger.

Target: Nothing X (`com.nothing.smartcenter`) 3.10.5, delivered as an `.apkm` split bundle.

### 2. Why several tools

Nothing X is built with Flutter. Dart is compiled ahead of time into `libapp.so` (Dart 3.13.2, a single unified snapshot: `_kDartSnapshotData` and `_kDartSnapshotText`). That library has no Java bytecode and no symbols a normal tool understands.

| Tool | What it sees | What it cannot do | Role here |
|---|---|---|---|
| jadx 1.5.7 | Java/Kotlin: Android shell, native plugins, Pigeon bridge classes | The Dart logic | Found the news player (Media3/ExoPlayer service, Retrofit API), the GPT content provider, Pigeon message shapes |
| Ghidra 12.2 | Raw ARM64 in `libapp.so` and `libflutter.so` | Dart names, types and the object pool mean nothing to it | Native-level inspection and cross-checking of addresses and branch logic |
| blutter | Parses the Dart snapshot: class and function names, object pool, annotated asm | Did not emit asm for `[dart:mixin_deduplication]` functions | The main source of readable Dart logic |
| Helper scripts | See section 4 | Static only | Filled blutter's gaps |

### 3. Pipeline

```
Nothing X .apkm (split bundle)
   |  unpack
   v
base.apk + split_config.arm64_v8a.apk  -> apk/
   |                         |
   | jadx                    | native/lib/arm64-v8a/libapp.so + libflutter.so
   v                         v
 jadx/ (Java shell)       blutter (+ PR #229 patch, VS Build Tools)
                             v
                      blutter_out/: asm/, pp.txt, objs.txt, ida_script/
                             |
          summarize.py / dartdis.py / xref.py / Ghidra cross-checks
                             v
        tools/re/watch-face-protocol.md, tools/re/news-voice-protocol.md
                             v
                       CMF Desk implementation
```

### 4. Step by step, with the setup problems

1. **Unpack.** The `.apkm` was extracted into `base.apk` and the arm64 split. The split holds the native libraries, which are under `tools/re/smartcenter/apk/native/lib/arm64-v8a/`.
2. **jadx.** Run on the APK to get the Java side. It confirmed the app is Flutter and revealed the news player service, the Retrofit news API and the exported GPT content provider.
3. **Ghidra 12.2.** It needs JDK 25. JDK 21 was rejected, so Temurin 25 was installed and pinned through `JAVA_HOME_OVERRIDE` in Ghidra's `support/launch.properties`.
4. **blutter.** It had several hurdles:
   - It needs `libflutter.so` as well as `libapp.so`, so both were extracted.
   - It compiles a Dart-runtime-specific analyser, which requires Visual Studio Build Tools. They were installed on the D: drive (C: was nearly full) and `vcvars64` is called before the build. The first run log shows `vswhere.exe` was not found, before the environment was set up through `tools/run_blutter.bat`.
   - It failed looking up `_kDartVmSnapshotData`, because Dart 3.13 uses a single snapshot rather than separate VM and isolate snapshots. The fix was the unmerged upstream pull request #229, saved as `tools/re/pr229.diff` and applied to the local blutter checkout.
   - Run with `tools/run_blutter.bat`, which sets up the compiler environment and calls blutter on the arm64 library folder, writing to `tools/re/smartcenter/blutter_out`.
5. **Reading the output.** Watch code lives in `blutter_out/asm/flutter_nothing_link/src/` (under `base/bluetooth/watch/`; "dial" means watch face). `pp.txt` is the object pool (strings, constants), `objs.txt` the object dump, and `libapp_strings.txt` the strings from the library.
6. **Gap: mixin-deduplicated functions.** blutter emitted no asm for these, yet every news, voice and recording handler (`aiNewsReceived`, `gptReceived`, `audioRecordReceived`) is one. The fix was our own disassembler, below.
7. **Cross-checks.** Handler logic was confirmed against the raw instructions, remembering that a Dart small integer `n` appears as the immediate `2n` in AOT code (for example `cmp w0,#0x14a` means 0xA5).

Helper scripts in `tools/re/`:

| Script | Purpose |
|---|---|
| `summarize.py` | Summarises a blutter `.dart` asm file: per function, the strings, integer constants and calls it uses |
| `dartdis.py` | Disassembles a Dart function directly from `libapp.so` with capstone. It annotates object-pool loads (`x27`) from `pp.txt`, names `bl` targets from blutter's `addNames.py`, and halves Smi immediates |
| `dd.sh` | Shell wrapper around `dartdis.py` taking an address or name substring. It currently points at a session-specific library folder for capstone and pyelftools, so adjust that path |
| `xref.py` | Finds every `bl` call site of given function addresses in `libapp.so` |

### 5. From findings to protocol notes

Each finding was written into a note with a confidence tag: **C** (read from code), **I** (inferred) or **?** (open). Each ID or layout cites the Dart source path and function address, so it can be rechecked. Where a value is inferred (for example byte order of a volume pair) the note says so.

Key results:

- **Framing (C).** Packets are `[F5][len][cmd1][count][index][cmd2][payload]`. The payload is AES-128-CBC of the data plus a little-endian CRC32, with a fixed IV. This matches the existing `backend/protocol.py`. Some commands use a different key, selected by an `NtWatchSecret` enum. What the two key values mean is still unknown.
- **Watch faces.** Flow: negotiate (`FFFF/8052`), start (`9063` for custom faces or `9075` for store faces), the watch's result code (`A063`/`A075`, including a length-error code), then the watch requests byte ranges (`9064`), the phone sends data packets (`905F`), and an end command (`9065`). Cancel uses `90DD`. Start payload fields, particularly the meaning of the two 32-bit values and the style block layout, are only partly decoded. The face file format and size limits are unresolved. The note records a report that an oversized custom face bricked a watch, so size checks matter.
- **Essential News.** It is phone-side audio. The phone downloads AI news podcasts and plays them with ExoPlayer, and the watch is only a remote control and now-playing display. Commands: `a0d5` (watch requests sync), `90d5` (play state, index, duration and position), `a0d6` (play/pause or volume), `90d6` (volume report), `90d7` and `a0d7` (A2DP check). A minimal emulation sequence is described. It is untested on a real watch.
- **Voice.** The app is not in the voice audio path. The only GPT traffic (`908a`/`908b`/`a08a`/`a08b`) is capability and settings. The assistant is a Classic Bluetooth feature (HFP), which also explains the watch's "activate Bluetooth on your phone" message and why the remote camera shows the same one. A PC would need a real BR/EDR connection and an HFP audio-gateway implementation that exposes the voice-activation trigger.
- **AI Recording.** The only watch-to-phone audio over BLE is a store-and-forward Opus recording (`9097`/`9098`/`9099`). Only the IDs were mapped.

### 6. Limits and caveats

- **Static analysis only.** No packet was sent to the watch during mapping. This follows a standing rule: no risky or write-type commands (settings changes, watch-face changes) without asking. The notes label commands that persist settings, such as `908a [01 xx]`, as risky, and `ffff/8051 [02 01]` as moderate.
- Nothing in the notes is verified against a live watch. Inferred and open items are tagged in the notes.
- The watch firmware was not analysed, so claims about firmware behaviour (for example the HFP assumption) are inferences.
- Ghidra was used for native-level inspection and cross-checking. No Ghidra project export is kept in the repo, so findings that came from it appear only through the protocol notes.
- The result applies to Nothing X 3.10.5 and Dart 3.13.2. A different app version changes addresses and may change behaviour.
- The `tools/` folder is git-ignored. It holds the APKs, decompiled output and tools, so none of it is in version control. Only the `tools/re` notes and scripts are written up here.

### 7. How to re-run it

1. Obtain the Nothing X 3.10.5 `.apkm` and unpack it into `tools/re/smartcenter/apk/`. The arm64 split must supply `native/lib/arm64-v8a/libapp.so` and `libflutter.so`.
2. Install JDK 25 (for Ghidra) and Visual Studio Build Tools (on a drive with space).
3. Check out blutter into `tools/blutter`, apply `tools/re/pr229.diff` and create its Python virtual environment.
4. Run `tools/run_blutter.bat`. Adjust the paths in it if the repo or Build Tools live elsewhere.
5. Run jadx on the APKs, with output to `tools/re/smartcenter/jadx`.
6. Install `capstone` and `pyelftools` for the helper scripts. Run them with `python -I`, for example `dd.sh <addr|name>` or `python -I xref.py <addr>`.
7. Compare results against `tools/re/watch-face-protocol.md` and `tools/re/news-voice-protocol.md`, and keep the C/I/? confidence tags when extending them.

### 8. Where things are

| Item | Path |
|---|---|
| Watch-face notes | `tools/re/watch-face-protocol.md` |
| News and voice notes | `tools/re/news-voice-protocol.md` |
| Scripts | `tools/re/summarize.py`, `dartdis.py`, `dd.sh`, `xref.py` |
| blutter patch | `tools/re/pr229.diff` |
| blutter launcher | `tools/run_blutter.bat` |
| Decompiled output | `tools/re/smartcenter/` (`apk/`, `jadx/`, `blutter_out/`, `libapp_strings.txt`) |

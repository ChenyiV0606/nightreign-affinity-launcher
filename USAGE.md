# NIGHTREIGN affinity launcher · technical notes

## Requirements

- Windows 10 or 11, 64-bit Python 3.10 or later with py.exe or python.exe on PATH. Only the Python standard library is used.
- Steam desktop client running and signed in on the same Windows account. Install NIGHTREIGN through Steam and leave the game closed before launching.
- One Windows processor group with 8–64 logical processors and the default Steam process affinity. The hardware range is a guardrail. Only one 16-logical-processor PC has gameplay feedback for the original local implementation.

## Run

1. Extract the folder. Keep both command files next to launcher.py. Run as your normal user.
2. Double-click **Check.cmd** to inspect Steam and the proposed mask. With the game closed this checks prerequisites only. It does not test write permissions.
3. Double-click **Launch.cmd** once. Keep the window open and avoid starting other Steam apps until Steam affinity has been restored. New processes can inherit the temporary mask.
4. With the game running, **Check.cmd** can also read the game and worker masks. On the original 16-processor system the expected value for both is 0xFFFB. The value depends on your system. Verification checks affinity only. It cannot determine whether gameplay improved.

From a terminal in this folder, use these equivalent commands.

~~~text
py -3 -I -B launcher.py --check
py -3 -I -B launcher.py --launch
~~~

## Behavior and recovery

The launcher checks the path of the running Steam client against its per-user Windows registration. It temporarily clears bit 2 of Steam's hard process affinity and requests Steam app 2622380. As soon as nightreign.exe appears, or after a 75-second launch timeout, it attempts to restore the original Steam process mask. A separate helper holds a handle to the same Steam instance for recovery on unexpected parent exit. If another program assigns a different mask, the launcher leaves that value alone.

The game retains its inherited mask for this session. Logical CPU 2 is unavailable to the entire game, which can reduce performance on some systems. This tool does not disable a processor in Windows. To return to the usual behavior, exit the game and start it from Steam normally. If Steam restoration could not be verified, close the game when convenient, fully exit Steam and reopen it.

A warning about an unavailable worker can mean the game is still starting, the thread name changed, or Windows denied the query. Wait and run Check.cmd again. No game files are edited. The tool requests query access only to the game and its threads. It keeps the standard Steam launch path. This is an unofficial utility with no guarantee of compatibility with game updates or anti-cheat policies.

## Mechanism and prior work

[oskarwirga's independent NIGHTREIGN investigation](https://github.com/oskarwirga/nightreign-intel-affinity-patch/blob/main/BLOG_POST.md) documented a request for thread mask 0xE on EWP_LOW_Single_Clus1. This project uses that observation. No third-party patch code, DLL or game assets are included.

[Windows thread affinity rules](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadaffinitymask) require every requested processor to be allowed by the process. Excluding logical CPU 2 makes a request for 1, 2 and 3 invalid. The intended result is that the worker keeps the broader inherited mask. Other versions or configurations may behave differently.

## Tests

Run the following command from this directory. The tests exercise mask selection, error paths, restoration and Windows affinity inheritance in isolated Python processes. They do not start Steam or the game.

~~~text
py -3 -I -B test_launcher.py
~~~

## License

These [usage notes](https://github.com/ChenyiV0606/nightreign-affinity-launcher/blob/main/USAGE.md) © 2026 [ChenyiV0606](https://github.com/ChenyiV0606) are licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ([full text](LICENSE-CC-BY-4.0.txt)). The launcher, tests and command scripts are covered by the [MIT License](LICENSE).

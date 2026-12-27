# NIGHTREIGN stutter on PC — the clue was screen sharing

[中文版](README.zh-CN.md) · [Python launcher notes](USAGE.md) · [Source](launcher.py)

I used to start a screen share just to play **ELDEN RING NIGHTREIGN**. Sharing the game window in Oopz would bring the frame counter back toward 60 FPS and make the game feel much smoother. I could stop sharing halfway through a run and the stutter would come right back.

What finally worked for me was to start the game with **one fewer logical CPU** available. In actual matches, that worked **far better than screen sharing**. That's my experience on one PC. The interesting part, and the reason I'm writing this down, is how taking one CPU away from the game could give one of its threads *more* places to run.

> **Who did what** — I'm the player and owner of this repository. I found the screen-sharing workaround, ran the gameplay tests and judged the results. I worked with OpenAI Codex to investigate. Codex wrote the capture and launcher scripts, analyzed my local traces, and drafted both language versions of this article from our investigation and my feedback.

## The FPS counter missed most of it

My setup was Windows 11, an Intel Core i5-12600KF with 16 logical processors, and the Steam version of NIGHTREIGN 1.3.3.0. I'd tried a Process Lasso CPU Sets rule for Steam and removed some unused virtual display drivers. Neither made a noticeable difference for me.

Switching screen sharing on a schedule in a fast co-op game was a pain. So we lined up PresentMon frame times with Windows scheduling events (ETW) and used GPU video encoder activity as a rough marker for sharing. We kept foreground gameplay with a stable encoder reading around each frame. Other apps can also use the encoder, and the fights weren't identical.

**These numbers are from one five-minute run before we built the launcher.** About four minutes passed those filters.

| GPU video encoder | Usable time | Average FPS | P99 frame time | Frames over 33.33 ms per minute |
|---|---:|---:|---:|---:|
| Inactive | 180.45 s | 55.86 | 59.99 ms | 107.4 |
| Active | 60.00 s | 56.80 | 30.37 ms | 29.0 |

Less than one FPS separated the averages. Yet the frequency of long frames fell by almost three quarters while the encoder was active. At 60 FPS, a frame normally has 16.67 ms. A 60 ms frame is easy to feel even when the next few arrive on time.

## What happened during one hitch

Here are five consecutive frames from that run. We tracked a particular event where Windows switched from a game worker to the thread submitting frames. The worker was still **Ready** — it could run, but it had to wait for CPU time. The last column shows the longest such wait within each frame.

| Frame | Time between presents | GPU busy | Worker ready after that switch |
|---|---:|---:|---:|
| Two before | 18.05 ms | 13.65 ms | 0 ms |
| One before | 38.31 ms | 13.92 ms | 23.68 ms |
| **Hitch** | **135.97 ms** | **13.49 ms** | **124.01 ms** |
| One after | 23.19 ms | 13.42 ms | 0 ms |
| Two after | 13.95 ms | 13.38 ms | 1.55 ms |

GPU busy time barely moved. During the hitch, the worker finally got CPU time again just **1.75 ms** before the next present. The columns overlap in time, so don't add them together.

Across 13,487 usable frames, that same kind of wait exceeded 10 ms in **331 of 352 long frames (94.0%)** and **60 of 13,135 other frames (0.46%)**. A long frame naturally gives a wait more room to occur. The association alone can't tell us which caused which.

The most useful clue was **where the worker ran**. Across 60,416 dispatches in the full trace, it only ever ran on logical CPUs 1, 2 and 3. CPUs 2 and 3 share one physical core on my machine. A low overall CPU reading wouldn't tell me whether this particular thread could get a turn.

## The missing piece from another player

[oskarwirga's investigation of the same game version](https://github.com/oskarwirga/nightreign-intel-affinity-patch/blob/main/BLOG_POST.md) deserves the credit for identifying the call. They traced NIGHTREIGN requesting `SetThreadAffinityMask` with `0xE`, the mask for logical CPUs 1, 2 and 3. The thread then took the name `EWP_LOW_Single_Clus1`.

Our original trace had thread IDs without names. The placement matched exactly, which made this a strong lead. We could read the worker's name on subsequent launches, but we can't retroactively identify that first thread with certainty.

This also explained why my old Process Lasso experiment could miss the problem. Even if the game inherited my preference for CPUs 0–11, that range still included 1, 2 and 3. [Windows gives a restrictive affinity mask precedence over conflicting CPU Sets.](https://learn.microsoft.com/en-us/windows/win32/procthread/cpu-sets)

## Why I left out CPU 2

I wanted to keep launching through Steam. The other player's offline DLL approach wasn't a fit for how I play. We tried a different route based on [Microsoft's documentation for SetThreadAffinityMask](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadaffinitymask).

Windows requires the entire thread mask to fit inside the process mask. If even one requested CPU is outside it, the whole request fails. Windows doesn't silently trim the request to the remaining two CPUs.

| On this 16-processor PC | Mask | Allowed logical CPUs |
|---|---|---|
| Normal process | `0xFFFF` | 0–15 |
| Worker request reported by oskarwirga | `0x000E` | 1, 2, 3 |
| Process launched without CPU 2 | `0xFFFB` | 0, 1, 3–15 |

We checked that behavior in a separate Python process. With `0xFFFB` in effect, the `0xE` request failed with Windows error 87. CPU 2 is simply a member of the requested set. I have no evidence that anything is wrong with that processor.

The [launcher](launcher.py) temporarily excludes logical CPU 2 from Steam's hard process affinity and asks Steam to start app `2622380`. Once the game process appears, it restores Steam's original process mask. On my first launch that took about four seconds. The game kept the inherited mask. **If the game makes that same request, the worker can keep the wider mask.** We observed the resulting masks without intercepting calls inside the game.

## What I could verify

- Across four launches with my local version, the game and the named worker both reported `0xFFFB`.
- In one follow-up trace, the worker actually ran on **all 15 allowed logical CPUs** over 12,057 dispatches. This trace mostly covered the menu and background time, so it only checks placement.
- Once I got back into matches, **the improvement was much bigger than what I'd been getting from sharing the window**. I didn't collect a matched gameplay benchmark after the change. I still don't know why sharing helped in the first place.

## If this sounds familiar

The first thing I'd check is the **worker's mask during a normal Steam launch**. You can do that without changing affinity. On a supported setup, run [Check.cmd](Check.cmd) with the game open and look for `EWP_LOW_Single_Clus1`. A warning that the launcher mask wasn't verified is expected on a normal launch. If the worker already has the full process mask, this particular explanation is a weak fit. An unreadable worker is inconclusive.

If you see `0xE` and want to try the idea, read [the setup and recovery notes](USAGE.md) first. The example needs **64-bit Python 3.10+** on Windows. Exit the game, leave Steam signed in, then run [Launch.cmd](Launch.cmd) from the extracted folder. Avoid starting other Steam apps until Steam's mask is restored. To go back, exit the game and launch normally from Steam.

The whole game loses access to one logical processor for that session. This may hurt performance elsewhere. The scripts use the normal Steam launch path, query the game read-only, and install no files into it. I can't guarantee compatibility with future updates or anti-cheat policies.

I'm sharing a troubleshooting lead and a Python example. The public version generalizes path detection and mask calculation. It passed isolated tests and a read-only Steam check. My gameplay experience is with the original local version. If you only take one idea from this, compare a hitch with **where a ready thread was allowed to run**.

## Licenses

Copyright © 2026 [ChenyiV0606](https://github.com/ChenyiV0606).

- **Code** — The Python launcher, tests and Windows command scripts are licensed under the [MIT License](LICENSE).
- **Writing** — This article, its [Chinese version](README.zh-CN.md) and the [usage notes](USAGE.md) are licensed under [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). The [full license text](LICENSE-CC-BY-4.0.txt) is included.

When sharing or adapting the writing, credit ChenyiV0606, link to [the original project](https://github.com/ChenyiV0606/nightreign-affinity-launcher) and the license, and indicate any changes. Third-party works linked here retain their own terms.

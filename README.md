<div align="center">
  <img src="docs/images/logo.png" alt="DBdrag Racing" width="720">

  <h1>Old hardware. New competition.</h1>

  <p><strong>Linux-compatible software for old TERM-LAB (PCMCIA-based) competition measurement equipment.</strong></p>

  <p>
    <img src="https://img.shields.io/badge/platform-Linux-f4ff00?style=flat-square&labelColor=101822" alt="Linux">
    <img src="https://img.shields.io/badge/interface-native%20Python%20%2B%20Tk-f4ff00?style=flat-square&labelColor=101822" alt="Native Python and Tk">
    <img src="https://img.shields.io/badge/hardware-PCMCIA-f4ff00?style=flat-square&labelColor=101822" alt="PCMCIA hardware">
  </p>

  <p><a href="#the-interface">Interface</a> · <a href="#get-running">Get running</a> · <a href="#competition-day">Competition day</a> · <a href="#project-status">Project status</a></p>
</div>

---

Keep the original interface box and pressure sensors. Bring the measurement desk and audience display to Linux.

DBdrag Racing combines native PCMCIA acquisition, SPL measurement, spectrum analysis and competition control in a dark interface with bright yellow digital readouts. It runs natively on Linux.

> This is an independent project. It is not affiliated with, endorsed by, or sponsored by TERM-LAB, its rights holders or the manufacturers of the supported hardware. Product names and trademarks belong to their respective owners and are used solely to identify compatible equipment.

## The interface

### Built for the audience

A detachable **Audience display** puts the score, frequency, competitor and system details on a second screen. Run one lane, two lanes side by side, or separate lane windows. Each window has independent fullscreen control.

![Two-lane audience display with fictional competitors and synthetic scores](docs/images/audience-display.png)

### Everything the judge needs

Start rounds, watch both lanes, manage competitors and review completed runs from the laptop. Opponents stay grouped together in the results table.

![Competition desk showing fictional competitors and grouped demo results](docs/images/competition-desk.png)

### Deathmatch results

When the timed round ends, the higher peak SPL wins. The audience display automatically reveals **WINNER** and **DEFEATED** with a four-second animated introduction, each competitor’s name, peak SPL and its associated frequency. Show both results side by side or send each lane to a separate fullscreen display. Equal peaks produce a **DRAW**; incomplete or invalid rounds produce **NO RESULT**.

![Deathmatch WINNER and DEFEATED audience screens with fictional competitors and synthetic scores](docs/images/deathmatch-results.png)

### See the measurement

One-decimal SPL readouts, independent scopes and low-frequency spectra share the measurement workspace. The RTA workspace shows one selected microphone channel at a time.

![SPL workspace with synthetic pressure signals](docs/images/measurement.png)

<details>
<summary><strong>View the RTA workspace</strong></summary>

![Single-channel RTA workspace with synthetic input](docs/images/rta.png)

</details>

*All screenshots show the actual application with synthetic measurements and fictional competitors, systems and events. They are demonstrations, not recorded competition results.*

## What it does

| Measurement | Competition | Audience |
| --- | --- | --- |
| Two pressure inputs with individual K-factors | One- or two-lane rounds | Detachable, independent windows |
| SPL and dominant frequency | SPL peak, timed average and Deathmatch | Large yellow digital SPL and Hz |
| Scope and spectrum views | Historical dB Drag / Bass Race presets | Optional GET READY countdown |
| Peak hold, freeze and automatic peak clearing | Grouped run history, DQ, restore and rerun | WINNER / DEFEATED result animations |
| Selectable 1 / 2 / 5 / 10 / 15 Hz display refresh | Export one competitor, one run or all results | Optional idle results list |
| Single-channel RTA and 30-band input view | New rounds without clearing saved results | Independent fullscreen on each screen |

Display refresh controls presentation only. Acquisition, peak tracking and scoring continue between screen updates. Try **2 updates per second** for calmer digits.

## Competition modes

| Mode | Scoring |
| --- | --- |
| **SPL peak** | Highest SPL recorded during the round. |
| **Timed average** | Average of the supplied SPL readings over the round. |
| **Deathmatch** | Two competitors, one timed round: the higher peak SPL wins, followed by automatic audience result animations. |
| **dB Drag (2005)** | Historical peak-SPL preset. |
| **Bass Race (2005)** | Historical average-SPL preset with class-ceiling disqualification. |

Historical presets implement selected older rules and are not certified for current competition rules. The optional **10-second GET READY countdown** precedes scoring; measurements during the countdown do not count toward the round.

## Hardware

Developed and tested with the original **PCMCIA-based TERM-LAB interface**, ComputerBoards **PC-CARD DAS16/16** (`01c5:0038`) and a Getac B300 running Ubuntu. This is not a USB TERM-LAB driver and does not claim compatibility with later interfaces.

The tested box has four rear RJ45 pressure-sensor ports and two front balanced RTA connectors. The current app presents two pressure channels and one selected RTA channel. Hardware details and DKMS installation are in [driver/README.md](driver/README.md).

## Get running

Use Python 3.10 or newer, Tkinter, a C compiler and Linux Comedi support. NumPy is required for FFT and window processing. The target kernel needs the Comedi PCMCIA infrastructure and matching headers to build the driver.

On Ubuntu/Debian, install the application dependencies:

```sh
sudo apt update
sudo apt install git build-essential python3-tk python3-numpy alsa-utils dkms linux-headers-$(uname -r)
git clone https://github.com/TheRealSirHaXalot/dbdragracing-termlab-linuxalternative.git ~/dbdrag-racing
cd ~/dbdrag-racing
make
python3 dbdrag_racing.py
```

The interface opens without the card; live measurement requires the matching driver and connected hardware. Install the driver separately:

```sh
cd ~/dbdrag-racing/driver
sudo ./install-dkms.sh
```

Stop measurement before changing a loaded driver. The installer does not unload a driver already in use; reboot after the initial installation to load it. See the [driver notes](driver/README.md) for kernel and module-signing details.

In the app, enter each sensor's own label value under **Tools → Sensor calibration**. Calibration and event settings are created locally; no other machine's settings are bundled.

Optional desktop launcher and graphical-session service:

```sh
cd ~/dbdrag-racing
./packaging/install-user.sh
```

This installer expects the checkout at `~/dbdrag-racing` and enables the user service for the graphical session. Without it, launch the app directly with `python3 dbdrag_racing.py`.

The launcher uses a compact pulse emblem sized for standard desktop icons. Three optional logo wallpapers—[Pulse](assets/wallpapers/pulse.png), [Velocity](assets/wallpapers/velocity.png) and [Resonance](assets/wallpapers/resonance.png)—are installed in `~/.local/share/backgrounds/dbdrag-racing/`. Select one through your desktop's background settings. Installation keeps your current wallpaper.

### Updating an earlier installation

Stop the running application and disable its previous user service before enabling the renamed `dbdrag-racing.service`. The application now uses `~/.config/dbdrag-racing` for sensor settings and competition history, and `~/.local/state/dbdrag-racing` for logs (or the corresponding XDG directories).

To copy existing settings and saved results from a previous configuration directory:

```sh
./packaging/install-user.sh --import-settings /path/to/previous/configuration-directory
```

The import preserves the source files and refuses to overwrite existing destination settings. Remove the previous desktop launcher manually. Before installing the renamed `dbdrag-racing-cb-das16` DKMS package, remove any earlier custom DKMS package for this same module; check `dkms status`. The kernel module name remains `cb_das16_cs`.

## RTA and signal generator

![RTA signal-generator controls with a synthetic input signal](docs/images/rta-generator.png)

Open **Tools → RTA & signal generator** (**F5**) or **Setup / Generator** in the RTA workspace.

- **Generator:** sine, square, triangle, rising/falling sawtooth and white noise. Choose the ALSA output device, left/right/both channels, frequency and digital peak level. A level slider and numeric dBFS entry adjust a running fixed signal; level is locked during a sweep to keep excitation constant. Coarse range adjustment and a fine frequency control work independently of input capture. Output always starts **OFF**, defaults to **−40 dBFS**, and stops when the application closes.
- **Sweep:** run a single sine sweep with adjustable start/end frequencies, duration (1–600 seconds), and logarithmic or linear spacing, in either direction. In **F5 → Sweep**, set the range and press **Start sweep**. RTA capture starts if needed, previous spectrum peaks are cleared, and the amber per-bin peak curve accumulates independently of the display update rate. Output stops automatically; after the final response frame the curve is retained while the live yellow trace continues. Clear the curve, run another sweep, or export it as frequency/peak-dBFS CSV. **Stop sweep** preserves the partial curve.
- **Input:** keep the front PCMCIA microphone inputs or select the computer’s soundcard input. PCMCIA supports the 44.1 / 48 / 50 kHz presets; soundcard input supports 44.1 / 48 kHz. Stereo input levels and clipping are monitored separately.
- **Analysis:** choose 1024–65536 FFT samples, seven window functions, linear or logarithmic frequency axes, linear or dBFS amplitude, display decay and scope trigger edge/level. Show a spectrum and scope, or add the 30-band view. One selected channel remains visible at a time.
- **Response:** store a measured 30-band reference, compare subsequent measurements, save/load the reference and export CSV. Input and FFT settings must match; quiet or unresolved bands remain unavailable. Comparison uses the measured levels before display decay.

For a speaker-response test, connect the **PC line/headphone output to the sound system input** and capture the response with the RTA microphone. For an electrical loopback test, use a confirmed line-level input.

**Output ON/OFF** controls the generator; **Start/Stop measurement** controls the analyzer. Changing the analyzer settings requires stopping measurement. Generator levels are digital levels, not calibrated connector voltages, and computer mixer settings affect the physical output.

The spectrum-and-scope layout is useful with shorter FFTs for faster updates. Use a longer FFT for low-frequency band resolution. Stored-reference comparison is a level comparison, not a synchronized two-channel transfer-function measurement.

For sweeps, slower sweeps and shorter FFT windows reduce frequency smearing; longer FFTs improve low-frequency resolution. The retained curve is the maximum measured input spectrum, including room response, microphone response and noise. It is not an absolute SPL calibration or a normalized transfer function.

**Finding a strong bass response:** with measurement and output stopped, choose **F5 → Sweep → Bass resonance preset** for a 20–100 Hz, 60-second logarithmic sweep and a 32768-sample Hann FFT. The **Peak response** readout gives the strongest retained frequency and its dBFS level; an amber vertical marker identifies it on the spectrum. Peak search is limited to the swept range, so unrelated high-frequency noise cannot win. Frequency precision depends on FFT bin spacing (about 1.53 Hz at 50 kHz with this preset). Check nearby fixed tones to refine the result. This identifies the strongest measured speaker/system/cabin response at the microphone position; it does not isolate the car's natural resonance or measure air velocity.

![Sweep controls with a synthetic response curve](docs/images/rta-sweep.png)

![Retained amber spectrum peaks over the yellow live spectrum, using synthetic data](docs/images/rta-sweep-peaks.png)

## Competition day

1. Open **Competition desk** with **F6**. Enter the event, round, competitors, systems and classes.
2. Choose a scoring mode, duration and lane count. Enable the optional 10-second countdown if wanted.
3. Open **Audience display** with **F7**, move it to the audience monitor and press **F11**.
4. Press **Start round**. Only the active round contributes scored readings; the countdown is excluded.
5. Review the grouped results, export them, or use **New round** to prepare the next run. Rerunning preserves the original result.

For a quick test outside competition, use **Start measurement** in the main window. It does not create a scored round.

| Shortcut | Action |
| --- | --- |
| F6 | Competition desk |
| F7 | Audience display |
| F8 | Peak hold / live |
| F9 | Freeze / release |
| Ctrl+K | Clear peaks |
| F11 / Escape | Enter / leave fullscreen |

Completed history currently retains up to **100 rounds** locally. Export results regularly for long-term event archives. Clear-list and result amendments are operator actions; they do not alter raw measurements. Exports support CSV and JSON.

## Project status

**Available:** PCMCIA acquisition, two-channel SPL measurement, peak-frequency tracking, oscilloscope and spectrum views, PCMCIA or soundcard RTA input, a six-waveform audio generator, stored-reference response comparison, competition control and audience displays.

**In development:** calibrated microphone SPL, RTA quality scoring and broader physical validation.

RTA levels are displayed in **dBFS**, or as linear millivolts for PCMCIA inputs. Stored-reference differences use relative **dB**. Absolute calibration and broader hardware validation remain in progress. The software is not certified for official competition use; historical scoring presets do not establish compliance with current competition rules.

## Repository contents

Linux application, PCMCIA driver, hardware capture helper, installation files and interface assets.

## License

- **Application and capture helper:** [GPL-3.0-or-later](LICENSE).
- **PCMCIA driver:** [GPL-2.0-or-later](LICENSES/GPL-2.0-or-later.txt).

See [NOTICE.md](NOTICE.md) for third-party and artwork notices.

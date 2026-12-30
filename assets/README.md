# Interface artwork

`dbdrag-racing.png` is the project's custom yellow and white wordmark. `sensor-placement.png` is the supplied installation reference shown under Help → Sensor setup.

The README logo uses the same artwork. Interface screenshots in `docs/images/` show the actual UI with synthetic measurements and fictional competitors, systems and events. They contain no live competition records or machine-specific calibration data.

`docs/images/car-bass-peak.png` and `car-bass-sweep.png` show the actual RTA controls with synthetic bass data at the documented FFT resolution. `car-placement-comparison.png` is a separate illustrative chart, not an application screenshot or measured vehicle result.

`icons/` contains the compact yellow pulse and white racing-stripe desktop emblem at standard sizes from 16 to 512 pixels. The desktop installer registers it as `dbdrag-racing` in the user's icon theme.

`wallpapers/` contains three landscape desktop backgrounds at 1672 × 941 pixels:

- **Pulse:** dark carbon texture with yellow acoustic waves.
- **Velocity:** black and brushed-metal ribbons with yellow light trails.
- **Resonance:** a speaker diaphragm with yellow rim lighting.

The installer copies these backgrounds to `~/.local/share/backgrounds/dbdrag-racing/` (or the corresponding XDG data directory). Choose one in the desktop's background settings; installation preserves the current wallpaper. The wordmark used inside the application is unchanged.

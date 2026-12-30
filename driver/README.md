# PC-CARD DAS16/16 driver

Modified GPL-2.0-or-later Linux Comedi driver for the ComputerBoards PC-CARD DAS16/16, PCMCIA ID `01c5:0038`. Upstream author and license notices are preserved in the source.

Tested on a Getac B300 with Ubuntu and the original PCMCIA interface. Other cards and kernels have not been validated. This branch adds finite, hardware-paced input capture, cancellation and overflow recovery for the non-AO card. Aggregate capture is bounded to 100–100000 conversions/s; it does not implement the audio generator.

Install matching kernel headers and DKMS, then run:

```sh
sudo ./install-dkms.sh
```

The script installs version 0.2.0 and a card-specific active-desktop-user access rule. It does not reboot or unload a module already in use. Stop measurement before reloading the driver or rebooting. With Secure Boot enabled, locally built modules need the distribution's module signing/enrollment procedure.

For a local build only:

```sh
make -C /lib/modules/"$(uname -r)"/build M="$PWD" modules
```

Pressure acquisition uses differential ADC inputs 0–5, range 1 (±5 V), about 512 samples/s per input. Front RTA inputs use differential ADC 4/5 at ±2.5 V, up to 50000 samples/s per input. Factory coefficients are read from each card's CIS at runtime, not copied from another machine.

## yasmon v0.1.0

The first release of **Yet Another System Monitor**: a compact Linux terminal
monitor for CPU, memory, and GPU activity.

### Features

- Displays CPU load, frequency, and temperature.
- Displays RAM and swap usage.
- Displays GPU load, core and memory frequency, temperature, and VRAM usage
  when supported by the hardware and drivers.
- Shows fan speed when a sensor is available.
- Groups metrics into CPU, memory, and GPU panels with compact vertical bars.
- Colors panels by hardware vendor and shows detected hardware models.
- Prints one snapshot by default; use `yasmon --watch` for continuous updates.

Unavailable hardware readings are shown as `N/A`; the fan column is omitted
when no fan reading is available.

### Install

Download the package for your Linux distribution from the assets below.

Debian/Ubuntu:

```sh
sudo dpkg -i ./yasmon_0.1.0_amd64.deb
```

Arch Linux:

```sh
sudo pacman -U ./yasmon-0.1.0-1-x86_64.pkg.tar.zst
```

Then run:

```sh
yasmon
```

The native packages are built for Linux x86-64.

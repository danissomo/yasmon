# yasmon

Yet Another System Monitor for Linux terminals.

## Build

Install [uv](https://docs.astral.sh/uv/), then build a wheel and source
distribution:

```sh
uv build
```

The distributions are written to `dist/`.

## Build a native executable

With a C compiler installed, build a standalone Linux executable using Nuitka:

```sh
uv sync --group binary-build
uv run --group binary-build python -m nuitka \
  --onefile \
  --static-libpython=no \
  --onefile-tempdir-spec='{CACHE_DIR}/yasmon' \
  --output-dir=dist/native \
  --output-filename=yasmon \
  yasmon.py
```

The executable is written to `dist/native/yasmon`. This build is specific to
the current operating system and CPU architecture.

## Build Debian and Arch Linux packages

After building the native executable, create packages for the current host:

```sh
python3 scripts/build_packages.py
```

By default the script detects the distribution and builds its native package.
Use `--format deb` or `--format pacman` to select a format explicitly, or
`--format all` when both packaging tools are installed. Packages are written to
`dist/packages/`. Debian builds require `dpkg-deb`; Arch Linux builds require
`makepkg` and must be run on an Arch-compatible system. The package architecture
matches the build host.

Install a Debian package with:

```sh
sudo dpkg -i dist/packages/yasmon_*.deb
```

Install an Arch package with:

```sh
sudo pacman -U dist/packages/yasmon-*.pkg.tar.zst
```

## GitHub Actions releases

The GitHub Actions workflow builds both Linux packages on pushes and pull
requests and makes them available as workflow artifacts. Push a version tag
matching the version in `pyproject.toml` (for example, `v0.1.0`) to create a
GitHub Release with the `.deb` and pacman package attached.

## Install the executable command

Install the wheel as a uv tool to make the `yasmon` command available on your
`PATH`:

```sh
uv tool install ./dist/yasmon-*.whl
```

Run one snapshot with `yasmon`, or keep refreshing with `yasmon --watch`.

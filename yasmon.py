#!/usr/bin/env python3
"""
yasmon — Yet Another System Monitor
Linux terminal system monitor. Optional integrations: psutil, nvidia-smi, sensors.
Run once: uv run yasmon.py
Watch: uv run yasmon.py --watch
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import textwrap
from dataclasses import dataclass
from pathlib import Path

try:
    import psutil
except ImportError:
    raise SystemExit("Missing dependency: install it with: python3 -m pip install psutil")


# ── Layout: reorder entries here; groups are rendered in this order. ──────────
# Available keys:
# cpu_load, cpu_freq, cpu_temp, ram, swap,
# gpu_load, gpu_freq, gpu_temp, vram, vram_freq, fan
LAYOUT = {
    "CPU": ["cpu_load", "cpu_freq", "cpu_temp"],
    "MEMORY": ["ram", "swap"],
    "GPU": ["gpu_load", "gpu_freq", "gpu_temp", "vram", "vram_freq", "fan"],
}

METRIC_LABELS = {
    "cpu_load": "CPU load",
    "cpu_freq": "CPU freq",
    "cpu_temp": "CPU temp",
    "ram": "RAM load",
    "swap": "Swap load",
    "gpu_load": "GPU load",
    "gpu_freq": "GPU freq",
    "gpu_temp": "GPU temp",
    "vram": "VRAM load",
    "vram_freq": "VRAM freq",
    "fan": "Fan",
}

BAR_HEIGHT = 5
COLUMN_GAP = 0
ANSI_COLORS = {
    "amd": "\033[31m",
    "nvidia": "\033[32m",
    "intel": "\033[34m",
    "qualcomm": "\033[94m",
    "apple": "\033[37m",
    "unknown": "\033[33m",
}
ANSI_ESCAPE = re.compile(r"\033\[[0-?]*[ -/]*[@-~]")


def visible_width(text: str) -> int:
    return len(ANSI_ESCAPE.sub("", text))


def pad_visible(text: str, width: int) -> str:
    return text + " " * max(0, width - visible_width(text))


def center_visible(text: str, width: int) -> str:
    padding = max(0, width - visible_width(text))
    left = padding // 2
    return " " * left + text + " " * (padding - left)


@dataclass
class Metric:
    key: str
    label: str
    value: float | None
    maximum: float
    display: str
    vendor: str = "unknown"


def read_text(path: str | Path) -> str | None:
    try:
        return Path(path).read_text(errors="replace").strip()
    except (OSError, ValueError):
        return None


def read_int(path: str | Path) -> int | None:
    value = read_text(path)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def command_json(args: list[str], timeout: float = 1.5) -> dict | None:
    if not shutil.which(args[0]):
        return None
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=True
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def cpu_model() -> str:
    text = read_text("/proc/cpuinfo") or ""
    for line in text.splitlines():
        if line.lower().startswith(("model name", "hardware", "processor")):
            value = line.split(":", 1)[-1].strip()
            if value and not value.isdigit():
                return value
    return "CPU model unavailable"


def detect_vendor(text: str) -> str:
    s = text.lower()
    if any(x in s for x in ("advanced micro", "amd", "radeon", "authenticamd")):
        return "amd"
    if any(x in s for x in ("nvidia", "geforce", "quadro")):
        return "nvidia"
    if any(x in s for x in ("intel", "genuineintel", "arc graphics")):
        return "intel"
    if any(x in s for x in ("qualcomm", "adreno")):
        return "qualcomm"
    if "apple" in s:
        return "apple"
    return "unknown"


def cpu_vendor() -> str:
    text = (read_text("/proc/cpuinfo") or "")[:12000]
    return detect_vendor(text)


def hwmon_entries():
    """Yield (hwmon directory, device label/name)."""
    for base in glob.glob("/sys/class/hwmon/hwmon*"):
        name = read_text(Path(base) / "name") or ""
        device = read_text(Path(base) / "device/uevent") or ""
        yield Path(base), (name + " " + device).lower()


def temperatures(target: str) -> list[float]:
    result = []
    for base, identity in hwmon_entries():
        if target == "cpu" and not any(x in identity for x in ("cpu", "k10temp", "coretemp", "zenpower", "soc")):
            continue
        if target == "gpu" and not any(x in identity for x in ("gpu", "amdgpu", "nouveau", "nvidia", "i915", "xe")):
            continue
        for path in base.glob("temp*_input"):
            raw = read_int(path)
            if raw is not None and 1000 <= raw <= 150000:
                result.append(raw / 1000.0)
    return result


def max_temperature(target: str) -> float | None:
    values = temperatures(target)
    return max(values) if values else None


def hwmon_fan_rpm() -> float | None:
    values = []
    for base, _ in hwmon_entries():
        for path in base.glob("fan*_input"):
            rpm = read_int(path)
            if rpm is not None and rpm > 0:
                values.append(float(rpm))
    return max(values) if values else None


def discover_gpus() -> list[dict]:
    found = []
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        device = Path(card) / "device"
        vendor_id = (read_text(device / "vendor") or "").lower()
        if not vendor_id:
            continue
        mapping = {
            "0x1002": "amd", "0x10de": "nvidia",
            "0x8086": "intel", "0x5143": "qualcomm",
            "0x106b": "apple",
        }
        vendor = mapping.get(vendor_id, "unknown")
        name = (
            read_text(device / "product_name")
            or read_text(device / "product")
            or read_text(device / "uevent")
            or f"{vendor.upper()} GPU"
        )
        name = name.splitlines()[0][:64]
        found.append({"path": Path(card), "device": device, "vendor": vendor, "name": name})
    return found


def nvidia_data() -> dict | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,clocks.gr,clocks.mem,temperature.gpu,memory.used,memory.total,fan.speed",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5, check=True
        )
        rows = [x.strip() for x in p.stdout.splitlines() if x.strip()]
        if not rows:
            return None
        parts = [x.strip() for x in rows[0].split(",")]
        if len(parts) < 8:
            return None
        def number(s):
            try:
                return float(s)
            except ValueError:
                return None
        return {
            "name": parts[0], "load": number(parts[1]), "core_freq": number(parts[2]),
            "mem_freq": number(parts[3]), "temp": number(parts[4]),
            "vram_used": number(parts[5]), "vram_total": number(parts[6]),
            "fan_percent": number(parts[7]),
        }
    except (OSError, subprocess.SubprocessError):
        return None


def gpu_sysfs_data(gpu: dict | None) -> dict:
    data = {}
    if not gpu:
        return data
    dev = gpu["device"]
    # AMD exposes these values in sysfs on most amdgpu drivers.
    for key, filename in (
        ("load", "gpu_busy_percent"),
        ("core_freq", "pp_dpm_sclk"),
        ("mem_freq", "pp_dpm_mclk"),
        ("vram_used_bytes", "mem_info_vram_used"),
        ("vram_total_bytes", "mem_info_vram_total"),
    ):
        value = read_text(dev / filename)
        if value is None:
            continue
        if key in ("core_freq", "mem_freq"):
            # Frequency tables mark the active state with '*'.
            active = next((line for line in value.splitlines() if "*" in line), None)
            match = re.search(r"(\d+)\s*Mhz", active or "", re.I)
            if match:
                data[key] = float(match.group(1))
        else:
            try:
                data[key] = float(value)
            except ValueError:
                pass

    # Some drivers publish GPU clocks and temperatures through hwmon.
    for base, identity in hwmon_entries():
        if gpu["vendor"] not in identity and "gpu" not in identity:
            continue
        for path in base.glob("freq*_input"):
            raw = read_int(path)
            if raw:
                data.setdefault("core_freq", raw / 1_000_000)
        for path in base.glob("temp*_input"):
            raw = read_int(path)
            if raw and 1000 <= raw <= 150000:
                data.setdefault("temp", raw / 1000)
    return data


def format_freq(mhz: float | None) -> str:
    return f"{mhz / 1000:.2f} GHz" if mhz is not None and mhz >= 1000 else (
        f"{mhz:.0f} MHz" if mhz is not None else "N/A"
    )


def make_metrics() -> tuple[dict[str, Metric], dict]:
    cpu_v = cpu_vendor()
    gpu_list = discover_gpus()
    gpu = gpu_list[0] if gpu_list else None
    nv = nvidia_data() if gpu and gpu["vendor"] == "nvidia" else None
    gs = gpu_sysfs_data(gpu)

    if nv:
        gpu_name = nv["name"]
        gpu_vendor_name = "nvidia"
        gs.update({
            "load": nv["load"], "core_freq": nv["core_freq"],
            "mem_freq": nv["mem_freq"], "temp": nv["temp"],
            "vram_used_mb": nv["vram_used"], "vram_total_mb": nv["vram_total"],
        })
    else:
        gpu_name = gpu["name"] if gpu else "GPU not detected"
        gpu_vendor_name = gpu["vendor"] if gpu else "unknown"

    cpu_freq = None
    try:
        cpu_freq = psutil.cpu_freq().current if psutil.cpu_freq() else None
    except (AttributeError, OSError):
        pass
    cpu_temp = max_temperature("cpu")
    gpu_temp = gs.get("temp")
    if gpu_temp is None:
        gpu_temp = max_temperature("gpu")

    ram = psutil.virtual_memory()
    swap = psutil.swap_memory()
    cpu_load = psutil.cpu_percent(interval=None)
    fan_rpm = hwmon_fan_rpm()

    vram_used = gs.get("vram_used_mb")
    vram_total = gs.get("vram_total_mb")
    if vram_used is None and gs.get("vram_used_bytes") is not None:
        vram_used = gs["vram_used_bytes"] / 1024**2
        vram_total = gs.get("vram_total_bytes", 0) / 1024**2

    def metric(key, value, maximum, display, vendor="unknown"):
        return Metric(key, METRIC_LABELS[key], value, maximum, display, vendor)

    metrics = {
        "cpu_load": metric("cpu_load", cpu_load, 100, f"{cpu_load:.0f}%", cpu_v),
        "cpu_freq": metric("cpu_freq", cpu_freq, 6000, format_freq(cpu_freq), cpu_v),
        "cpu_temp": metric("cpu_temp", cpu_temp, 110, f"{cpu_temp:.0f} °C" if cpu_temp is not None else "N/A", cpu_v),
        "ram": metric(
            "ram", ram.percent, 100,
            f"{ram.percent:.0f}%\n{ram.used / 1024**3:.1f}/{ram.available / 1024**3:.1f}\nGiB",
            "unknown",
        ),
        "swap": metric(
            "swap", swap.percent, 100,
            f"{swap.percent:.0f}%\n"
            f"{swap.used / 1024**3:.1f}/{(swap.total - swap.used) / 1024**3:.1f}\n"
            "GiB",
            "unknown",
        ),
        "gpu_load": metric("gpu_load", gs.get("load"), 100, f"{gs['load']:.0f}%" if gs.get("load") is not None else "N/A", gpu_vendor_name),
        "gpu_freq": metric("gpu_freq", gs.get("core_freq"), 3000, format_freq(gs.get("core_freq")), gpu_vendor_name),
        "gpu_temp": metric("gpu_temp", gpu_temp, 110, f"{gpu_temp:.0f} °C" if gpu_temp is not None else "N/A", gpu_vendor_name),
        "vram": metric(
            "vram", (vram_used / vram_total * 100) if vram_used is not None and vram_total else None,
            100,
            f"{vram_used / vram_total * 100:.0f}%\n"
            f"{vram_used / 1024:.1f}/{(vram_total - vram_used) / 1024:.1f}\nGiB"
            if vram_used is not None and vram_total else "N/A",
            gpu_vendor_name,
        ),
        "vram_freq": metric("vram_freq", gs.get("mem_freq"), 3000, format_freq(gs.get("mem_freq")), gpu_vendor_name),
        "fan": metric("fan", fan_rpm, 5000,
                      f"{fan_rpm:.0f} RPM" if fan_rpm is not None else "N/A",
                      gpu_vendor_name),
    }
    meta = {
        "cpu_model": cpu_model(),
        "cpu_vendor": cpu_v,
        "gpu_model": gpu_name,
        "gpu_vendor": gpu_vendor_name,
        "memory_model": "System memory",
    }
    return metrics, meta


# Hardware pictograms from art.txt. Model names are printed below each frame.
ART = {
    "GPU": [
        "══╗┌─────┬┬─────────┬┬─────┐",
        " ┌╢│   ╭────╮     ╭────╮   │",
        " └╢│   │ ██ ╞═GPU═╡ ██ │   │",
        "  ║│   ╰────╯     ╰────╯   │",
        "  ║└──┬──┬───┬───┬───┬───┬─┘",
        "  ╨   └──┴───┴───┴───┴───┘  ",
    ],
    "CPU": [
        "  ┌─┴─┴─┴─┴─┐",
        " ─┤ ┌─────┐ ├─",
        " ─┤ │ CPU │ ├─",
        " ─┤ └─────┘ ├─",
        "  └─┬─┬─┬─┬─┘",
        ""
    ],
    "MEMORY": [
        " ┌─────────────┐",
        " │ ┌───┐ ┌───┐ │",
        " │ │RAM│ │RAM│ │",
        " │ └───┘ └───┘ │",
        " └─┬─┬─┬─┬─┬─┬─┘",
        ""
    ],
}


def colorize(text: str, vendor: str, enabled: bool) -> str:
    if not enabled:
        return text
    color = ANSI_COLORS.get(vendor, ANSI_COLORS["unknown"])
    return f"{color}{text}\033[0m"


def render_group_art(
    group: str, meta: dict, width: int, vendor: str, use_color: bool,
) -> list[str]:
    model_keys = {"CPU": "cpu_model", "MEMORY": "memory_model", "GPU": "gpu_model"}
    art = ART[group]
    art_width = max(len(line) for line in art)
    model = f"{meta[model_keys[group]]}"
    card_width = max(art_width, width)
    lines = []
    for line in art:
        lines.append(colorize(line.center(card_width), vendor, use_color))
    for line in textwrap.wrap(
        model, width=card_width, break_long_words=False, break_on_hyphens=False
    ) or [""]:
        lines.append(line.center(card_width))
    return lines


def render_group_metrics(
    keys: list[str], metrics: dict[str, Metric], width: int, use_color: bool,
) -> tuple[list[str], int]:
    items = [metrics[key] for key in keys if key in metrics]
    if not items:
        return [], 0

    max_value_width = max(1, width - 4)
    metric_widths = [
        min(
            max_value_width,
            max(len(item.label), *(len(line) for line in item.display.splitlines()), 1),
        )
        for item in items
    ]
    metric_rows: list[list[tuple[Metric, int]]] = []
    current_row: list[tuple[Metric, int]] = []
    current_width = 0
    for item, value_width in zip(items, metric_widths):
        box_width = value_width + 2
        needed_width = box_width + (1 if current_row else 0)
        if current_row and current_width + needed_width > width:
            metric_rows.append(current_row)
            current_row = []
            current_width = 0
            needed_width = box_width
        current_row.append((item, value_width))
        current_width += needed_width
    if current_row:
        metric_rows.append(current_row)

    lines = []
    max_row_width = 0
    for row in metric_rows:
        boxes = []
        for item, value_width in row:
            label_lines = textwrap.wrap(
                item.label, width=value_width, break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
            value_lines = []
            for display_line in item.display.splitlines() or [""]:
                value_lines.extend(textwrap.wrap(
                    display_line, width=value_width, break_long_words=True,
                    break_on_hyphens=False,
                ) or [""])
            content_lines = [line.center(value_width) for line in label_lines]
            for bar_row in range(BAR_HEIGHT):
                ratio = (
                    max(0.0, min(1.0, item.value / item.maximum))
                    if item.value is not None and item.maximum > 0 else 0.0
                )
                filled = round(ratio * BAR_HEIGHT)
                glyph = "█" if bar_row >= BAR_HEIGHT - filled else "░"
                content_lines.append(colorize(glyph.center(value_width), item.vendor, use_color))
            content_lines.extend(line.center(value_width) for line in value_lines)
            box = [
                "┌" + "─" * value_width + "┐",
                *["│" + line + "│" for line in content_lines],
                "└" + "─" * value_width + "┘",
            ]
            boxes.append(box)

        box_height = max(map(len, boxes))
        for box in boxes:
            while len(box) < box_height:
                box.insert(-1, "│" + " " * (len(box[0]) - 2) + "│")
        rendered_row = []
        for line_index in range(box_height):
            rendered_row.append((" ").join(
                box[line_index] for box in boxes
            ))
        row_width = max(map(visible_width, rendered_row))
        max_row_width = max(max_row_width, row_width)
        lines.extend(pad_visible(line, row_width) for line in rendered_row)
    return lines, max_row_width


def build_group_block(
    group: str, keys: list[str], metrics: dict[str, Metric], meta: dict,
    width: int, vendor: str, use_color: bool,
) -> tuple[list[str], int]:
    model_key = {"CPU": "cpu_model", "MEMORY": "memory_model", "GPU": "gpu_model"}[group]
    keys = [
        key for key in keys
        if key != "fan" or (key in metrics and metrics[key].value is not None)
    ]
    inner_limit = max(1, width - 2)
    metric_lines, metric_width = render_group_metrics(
        keys, metrics, inner_limit, use_color
    )
    content_width = min(
        inner_limit,
        max(metric_width, max(map(len, ART[group])), len(group) + 2),
    )
    art_lines = render_group_art(group, meta, content_width, vendor, use_color)
    contents = [*metric_lines]
    contents.extend(center_visible(line, content_width) for line in art_lines)
    top = colorize("╔" + "═" * content_width + "╗", vendor, use_color)
    bottom = colorize("╚" + "═" * content_width + "╝", vendor, use_color)
    lines = [top]
    lines.extend(
        colorize("║", vendor, use_color) + pad_visible(line, content_width)
        + colorize("║", vendor, use_color)
        for line in contents
    )
    lines.append(bottom)
    return lines, content_width + 2


def render_metrics(metrics: dict[str, Metric], meta: dict, width: int) -> None:
    use_color = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    blocks = []
    for group, keys in LAYOUT.items():
        vendor_key = {"CPU": "cpu_vendor", "MEMORY": None, "GPU": "gpu_vendor"}[group]
        vendor = meta[vendor_key] if vendor_key else "unknown"
        lines, block_width = build_group_block(
            group, keys, metrics, meta, width, vendor, use_color
        )
        blocks.append((lines, block_width, vendor))

    block_rows = []
    row = []
    row_width = 0
    for block in blocks:
        block_width = block[1]
        needed_width = block_width + (COLUMN_GAP if row else 0)
        if row and row_width + needed_width > width:
            block_rows.append(row)
            row = []
            row_width = 0
            needed_width = block_width
        row.append(block)
        row_width += needed_width
    if row:
        block_rows.append(row)

    for block_row in block_rows:
        height = max(len(lines) for lines, _, _ in block_row)
        for lines, block_width, vendor in block_row:
            while len(lines) < height:
                lines.insert(
                    -1,
                    colorize("║", vendor, use_color)
                    + " " * (block_width - 2)
                    + colorize("║", vendor, use_color),
                )
        for line_index in range(height):
            parts = []
            for lines, block_width, _ in block_row:
                line = lines[line_index] if line_index < len(lines) else ""
                parts.append(pad_visible(line, block_width))
            print((" " * COLUMN_GAP).join(parts).rstrip())


def render_snapshot() -> None:
    width = shutil.get_terminal_size((80, 24)).columns
    metrics, meta = make_metrics()
    print(f"YASMON — {time.strftime('%H:%M:%S')}")
    render_metrics(metrics, meta, width)


def cli() -> None:
    parser = argparse.ArgumentParser(description="Print system metrics once or keep watching.")
    parser.add_argument(
        "--watch", action="store_true", help="refresh the output continuously"
    )
    parser.add_argument(
        "--interval", type=float, default=1.0,
        help="refresh interval in seconds when --watch is enabled (default: 1)",
    )
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be a finite number greater than zero")

    psutil.cpu_percent(interval=None)
    try:
        while True:
            if args.watch and sys.stdout.isatty():
                print("\033[2J\033[H", end="")
            render_snapshot()
            if not args.watch:
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    cli()

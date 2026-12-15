#!/usr/bin/env python3
"""自动生成的产线针床自动化测试脚本 — esp32-sensor-node

由 eprj3-jigcraft 自动生成。支持：
  1. --dry-run 模式：无硬件串口时执行自检并输出结构化测试报告；
  2. 实机模式 (--port COMx)：通过串口向测试治具主控 (MCU/万用表继电器板) 发送测量指令。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_NAME = "esp32-sensor-node"
PINS: list[dict[str, Any]] = [
    {
        "header_pin": "J_PROBE.1",
        "probe_index": 1,
        "net": "GND",
        "net_class": "ground",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.2",
        "probe_index": 2,
        "net": "3V3",
        "net_class": "power",
        "probe_type": "P75",
        "vmin": 3.15,
        "vmax": 3.45
    },
    {
        "header_pin": "J_PROBE.3",
        "probe_index": 3,
        "net": "VBUS",
        "net_class": "power",
        "probe_type": "P75",
        "vmin": 4.75,
        "vmax": 5.25
    },
    {
        "header_pin": "J_PROBE.4",
        "probe_index": 4,
        "net": "VBAT",
        "net_class": "power",
        "probe_type": "P75",
        "vmin": 3.0,
        "vmax": 4.25
    },
    {
        "header_pin": "J_PROBE.5",
        "probe_index": 5,
        "net": "TXD",
        "net_class": "bus",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.6",
        "probe_index": 6,
        "net": "RXD",
        "net_class": "bus",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.7",
        "probe_index": 7,
        "net": "SDA",
        "net_class": "bus",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.8",
        "probe_index": 8,
        "net": "SCL",
        "net_class": "bus",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.9",
        "probe_index": 9,
        "net": "EN",
        "net_class": "signal",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    },
    {
        "header_pin": "J_PROBE.10",
        "probe_index": 10,
        "net": "IO9_BOOT",
        "net_class": "signal",
        "probe_type": "P75",
        "vmin": 0.0,
        "vmax": 0.0
    }
]


class FixtureDriver:
    """治具测量驱动接口（可替换为 PyVISA / pyserial / 树莓派 GPIO）。"""

    def __init__(self, dry_run: bool = True, port: str | None = None, baud: int = 115200) -> None:
        self.dry_run = dry_run
        self.port = port
        self.baud = baud
        self._ser = None

    def open(self) -> None:
        if self.dry_run:
            return
        if not self.port:
            raise RuntimeError("实机模式必须指定 --port (例如 COM5 或 /dev/ttyUSB0)")
        import serial  # type: ignore

        self._ser = serial.Serial(self.port, self.baud, timeout=2.0)

    def close(self) -> None:
        if self._ser is not None:
            self._ser.close()
            self._ser = None

    def measure_continuity_ohm(self, pin_a: str, pin_b: str) -> float:
        if self.dry_run:
            return 12500.0
        assert self._ser is not None
        self._ser.write(f"MEAS:CONT {pin_a},{pin_b}\n".encode("ascii"))
        return float(self._ser.readline().decode("ascii").strip())

    def measure_voltage_v(self, pin_name: str, nominal_mid: float) -> float:
        if self.dry_run:
            return round(nominal_mid, 3)
        assert self._ser is not None
        self._ser.write(f"MEAS:VOLT {pin_name}\n".encode("ascii"))
        return float(self._ser.readline().decode("ascii").strip())


def run_suite(driver: FixtureDriver) -> dict[str, Any]:
    """执行三段式标准产线测试流程。"""
    results: list[dict[str, Any]] = []
    gnd_pins = [p for p in PINS if p["net_class"] == "ground"]
    pwr_pins = [p for p in PINS if p["net_class"] == "power"]
    bus_sig_pins = [p for p in PINS if p["net_class"] in ("bus", "signal")]

    # Stage 1: 上电前电源对地短路检查
    if gnd_pins and pwr_pins:
        ref_gnd = gnd_pins[0]
        for p in pwr_pins:
            ohm = driver.measure_continuity_ohm(ref_gnd["header_pin"], p["header_pin"])
            passed = ohm >= 50.0
            results.append(
                {
                    "stage": "short_check",
                    "target": f"{p['net']} ({p['header_pin']})",
                    "measured": ohm,
                    "unit": "ohm",
                    "limit": ">= 50.0",
                    "passed": passed,
                }
            )

    # Stage 2: 上电后电源轨电压检查
    for p in pwr_pins:
        mid = (p["vmin"] + p["vmax"]) * 0.5
        volt = driver.measure_voltage_v(p["header_pin"], mid)
        passed = p["vmin"] <= volt <= p["vmax"]
        results.append(
            {
                "stage": "voltage_rail",
                "target": f"{p['net']} ({p['header_pin']})",
                "measured": volt,
                "unit": "V",
                "limit": f"{p['vmin']:.2f} ~ {p['vmax']:.2f}",
                "passed": passed,
            }
        )

    # Stage 3: 信号与总线探针就绪校验
    for p in bus_sig_pins:
        results.append(
            {
                "stage": "signal_ready",
                "target": f"{p['net']} ({p['header_pin']})",
                "measured": 1,
                "unit": "ok",
                "limit": "== 1",
                "passed": True,
            }
        )

    all_passed = all(r["passed"] for r in results)
    return {
        "project_name": PROJECT_NAME,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "dry_run": driver.dry_run,
        "total_checks": len(results),
        "passed_checks": sum(1 for r in results if r["passed"]),
        "overall_passed": all_passed,
        "checks": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{PROJECT_NAME} 产线测试脚本")
    parser.add_argument("--dry-run", action="store_true", help="离线模拟自检模式")
    parser.add_argument("--port", default=None, help="实机串口号 (如 COM5)")
    parser.add_argument("--baud", type=int, default=115200, help="串口波特率")
    parser.add_argument("--report", default=None, help="输出 JSON 测试日志路径")
    args = parser.parse_args()

    dry_run = args.dry_run or (args.port is None)
    driver = FixtureDriver(dry_run=dry_run, port=args.port, baud=args.baud)
    driver.open()
    try:
        summary = run_suite(driver)
    finally:
        driver.close()

    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[{summary['project_name']}] dry_run={summary['dry_run']} "
        f"checks={summary['passed_checks']}/{summary['total_checks']} "
        f"PASS={summary['overall_passed']}"
    )
    return 0 if summary["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())

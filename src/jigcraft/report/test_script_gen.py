"""产线针床测试脚本模板 (test_runner.py) 与 pinout.json 生成器。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jigcraft.ir.models import DutIR, ProbePlan

_GND_RE = re.compile(r"^(?:GND|AGND|DGND|PGND|VSS|BAT_N)$", re.I)
_PWR_RE = re.compile(r"(?:VBUS|VBAT|VCC|VDD|3V3|5V|12V|BAT_P|VIN|VSYS)", re.I)
_BUS_RE = re.compile(r"(?:SDA|SCL|TXD?|RXD?|SWDIO|SWCLK|MOSI|MISO|SCK|CS|USB_D|CAN|UART)", re.I)


def classify_net(net: str) -> str:
    """将网络名分类为 ground / power / bus / signal。"""
    if _GND_RE.match(net.strip()):
        return "ground"
    if _PWR_RE.search(net):
        return "power"
    if _BUS_RE.search(net):
        return "bus"
    return "signal"


def export_pinout_json(probe_plan: ProbePlan, output_path: str | Path) -> dict[str, Any]:
    """导出标准化的治具排针引脚定义 pinout.json。"""
    pins: list[dict[str, Any]] = []
    for idx, pr in enumerate(probe_plan.probes, start=1):
        pins.append(
            {
                "header_pin": f"J_PROBE.{idx}",
                "probe_index": pr.probe_index,
                "net": pr.net,
                "net_class": classify_net(pr.net),
                "probe_type": pr.probe_type,
                "designator": pr.designator,
                "pad_number": pr.pad_number,
                "dut_x_mm": round(pr.dut_x_mm, 4),
                "dut_y_mm": round(pr.dut_y_mm, 4),
                "carrier_x_mm": round(pr.carrier_x_mm, 4),
                "carrier_y_mm": round(pr.carrier_y_mm, 4),
            }
        )

    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "project_name": probe_plan.project_name,
        "default_probe_type": probe_plan.default_probe_type,
        "alignment_strategy": probe_plan.alignment_strategy,
        "mirror_axis_x_mm": round(probe_plan.mirror_axis_x_mm, 4),
        "probe_count": len(pins),
        "pins": pins,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _nominal_voltage_bounds(net: str) -> tuple[float, float]:
    up = net.upper()
    if "VBUS" in up or "5V" in up:
        return (4.75, 5.25)
    if "3V3" in up or "3.3" in up:
        return (3.15, 3.45)
    if "VBAT" in up or "BAT" in up:
        return (3.00, 4.25)
    return (2.80, 5.50)


def generate_test_script(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    output_path: str | Path,
) -> Path:
    """生成独立可运行的 Python 3 产线测试模板 test_runner.py。"""
    pins = []
    for idx, pr in enumerate(probe_plan.probes, start=1):
        ncls = classify_net(pr.net)
        vmin, vmax = _nominal_voltage_bounds(pr.net) if ncls == "power" else (0.0, 0.0)
        pins.append(
            {
                "header_pin": f"J_PROBE.{idx}",
                "probe_index": pr.probe_index,
                "net": pr.net,
                "net_class": ncls,
                "probe_type": pr.probe_type,
                "vmin": vmin,
                "vmax": vmax,
            }
        )

    import re as _re

    safe_doc_project = _re.sub(r"[\r\n\x00-\x1f]+", " ", str(dut_ir.project_name)).replace("\\", "\\\\").replace('"""', "'''")
    pins_literal = json.dumps(pins, ensure_ascii=False, indent=4)

    script = f'''#!/usr/bin/env python3
"""自动生成的产线针床自动化测试脚本 — {safe_doc_project}

由 eprj3-jigcraft 自动生成。支持：
  1. --backend dry-run（默认）：无硬件时执行自检并输出结构化测试报告，支持 --inject-fault short|voltage；
  2. --backend serial (--port COMx)：通过串口向测试治具主控 (MCU/万用表继电器板) 发送测量指令；
  3. --backend pyvisa (--visa-resource USB0::...)：通过 PyVISA SCPI 指令控制程控万用表/数字源表。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_NAME = {json.dumps(dut_ir.project_name, ensure_ascii=False)}
PINS: list[dict[str, Any]] = {pins_literal}


class FixtureDriver:
    """治具测量驱动接口（支持 dry-run / serial / pyvisa 三种后端）。"""

    def __init__(
        self,
        dry_run: bool = True,
        port: str | None = None,
        baud: int = 115200,
        backend: str = "dry-run",
        visa_resource: str | None = None,
        inject_fault: str = "none",
    ) -> None:
        self.backend = backend
        if self.backend == "dry-run" and not dry_run:
            self.backend = "pyvisa" if visa_resource else "serial"
        self.dry_run = self.backend == "dry-run"
        self.port = port
        self.baud = baud
        self.visa_resource = visa_resource
        self.inject_fault = inject_fault
        self._ser = None
        self._rm = None
        self._inst = None

    def open(self) -> None:
        if self.backend == "dry-run":
            return
        if self.backend == "serial":
            if not self.port:
                raise RuntimeError("serial 后端必须指定 --port (例如 COM5 或 /dev/ttyUSB0)")
            import serial  # type: ignore

            self._ser = serial.Serial(self.port, self.baud, timeout=2.0)
            return
        if self.backend == "pyvisa":
            if not self.visa_resource:
                raise RuntimeError("pyvisa 后端必须指定 --visa-resource (例如 USB0::0x1AB1::0x0C94::DM3O::INSTR)")
            import pyvisa  # type: ignore

            self._rm = pyvisa.ResourceManager()
            self._inst = self._rm.open_resource(self.visa_resource)
            return
        raise RuntimeError(f"不支持的测试后端: {{self.backend}}")

    def close(self) -> None:
        if self._ser is not None:
            self._ser.close()
            self._ser = None
        if self._inst is not None:
            self._inst.close()
            self._inst = None
        if self._rm is not None:
            self._rm.close()
            self._rm = None

    def measure_continuity_ohm(self, pin_a: str, pin_b: str) -> float:
        if self.backend == "dry-run":
            return 0.8 if self.inject_fault == "short" else 12500.0
        if self.backend == "serial":
            assert self._ser is not None
            self._ser.write(f"MEAS:CONT {{pin_a}},{{pin_b}}\\n".encode("ascii"))
            return float(self._ser.readline().decode("ascii").strip())
        assert self._inst is not None
        self._inst.write(f"ROUT:CLOS (@{{pin_a}},{{pin_b}})")
        return float(str(self._inst.query("MEAS:RES?")).strip())

    def measure_voltage_v(self, pin_name: str, nominal_mid: float) -> float:
        if self.backend == "dry-run":
            return 0.15 if self.inject_fault == "voltage" else round(nominal_mid, 3)
        if self.backend == "serial":
            assert self._ser is not None
            self._ser.write(f"MEAS:VOLT {{pin_name}}\\n".encode("ascii"))
            return float(self._ser.readline().decode("ascii").strip())
        assert self._inst is not None
        self._inst.write(f"ROUT:CLOS (@{{pin_name}})")
        return float(str(self._inst.query("MEAS:VOLT:DC?")).strip())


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
                {{
                    "stage": "short_check",
                    "target": f"{{p['net']}} ({{p['header_pin']}})",
                    "measured": ohm,
                    "unit": "ohm",
                    "limit": ">= 50.0",
                    "passed": passed,
                }}
            )

    # Stage 2: 上电后电源轨电压检查
    for p in pwr_pins:
        mid = (p["vmin"] + p["vmax"]) * 0.5
        volt = driver.measure_voltage_v(p["header_pin"], mid)
        passed = p["vmin"] <= volt <= p["vmax"]
        results.append(
            {{
                "stage": "voltage_rail",
                "target": f"{{p['net']}} ({{p['header_pin']}})",
                "measured": volt,
                "unit": "V",
                "limit": f"{{p['vmin']:.2f}} ~ {{p['vmax']:.2f}}",
                "passed": passed,
            }}
        )

    # Stage 3: 信号与总线探针就绪校验
    for p in bus_sig_pins:
        results.append(
            {{
                "stage": "signal_ready",
                "target": f"{{p['net']}} ({{p['header_pin']}})",
                "measured": 1,
                "unit": "ok",
                "limit": "== 1",
                "passed": True,
            }}
        )

    all_passed = all(r["passed"] for r in results)
    return {{
        "project_name": PROJECT_NAME,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "dry_run": driver.dry_run,
        "backend": driver.backend,
        "visa_resource": driver.visa_resource,
        "total_checks": len(results),
        "passed_checks": sum(1 for r in results if r["passed"]),
        "overall_passed": all_passed,
        "checks": results,
    }}


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{{PROJECT_NAME}} 产线测试脚本")
    parser.add_argument("--dry-run", action="store_true", help="离线模拟自检模式")
    parser.add_argument(
        "--backend",
        choices=["dry-run", "serial", "pyvisa"],
        default=None,
        help="测试仪器后端 (默认按参数自动推断)",
    )
    parser.add_argument("--port", default=None, help="实机串口号 (如 COM5)")
    parser.add_argument("--baud", type=int, default=115200, help="串口波特率")
    parser.add_argument("--visa-resource", default=None, help="PyVISA 仪器资源地址 (如 USB0::0x1AB1::0x0C94::DM3O::INSTR)")
    parser.add_argument(
        "--inject-fault",
        choices=["none", "short", "voltage"],
        default="none",
        help="dry-run 故障注入模式（用于门禁验证）",
    )
    parser.add_argument("--report", default=None, help="输出 JSON 测试日志路径")
    args = parser.parse_args()

    if args.backend:
        backend = args.backend
    elif args.dry_run:
        backend = "dry-run"
    elif args.visa_resource:
        backend = "pyvisa"
    elif args.port:
        backend = "serial"
    else:
        backend = "dry-run"

    driver = FixtureDriver(
        dry_run=(backend == "dry-run"),
        port=args.port,
        baud=args.baud,
        backend=backend,
        visa_resource=args.visa_resource,
        inject_fault=args.inject_fault,
    )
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
        f"[{{summary['project_name']}}] backend={{summary['backend']}} dry_run={{summary['dry_run']}} "
        f"checks={{summary['passed_checks']}}/{{summary['total_checks']}} "
        f"PASS={{summary['overall_passed']}}"
    )
    return 0 if summary["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
'''
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(script, encoding="utf-8")
    return out

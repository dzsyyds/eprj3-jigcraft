"""Fetch additional real EasyEDA Pro (.epro / .epro2) OSHW boards from GitHub.

Verifies each downloaded archive is a valid ZIP containing at least one PCB
document (.epcb / .epcb2 / .epru) and can be extracted into a non-empty DutIR
with pads and board outline. Writes provenance metadata to
benchmarks/corpus_manifest.json.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from jigcraft.eda.extractor import extract_from_eprj3

CORPUS_DIR = Path("benchmarks/oshw_corpus")
MANIFEST_PATH = Path("benchmarks/corpus_manifest.json")

EXISTING_BOARDS = [
    {
        "slug": "daplink_cbt6",
        "filename": "daplink_cbt6.epro",
        "repo": "rymcu/DAPLinkCBT6",
        "url": "https://github.com/rymcu/DAPLinkCBT6",
        "category": "Debugger / STM32",
    },
    {
        "slug": "guudbox_rp2040",
        "filename": "guudbox_rp2040.epro",
        "repo": "AkariiinMKII/GuudBox",
        "url": "https://github.com/AkariiinMKII/GuudBox",
        "category": "Controller / RP2040 Large",
    },
    {
        "slug": "beaconops_esp32c3",
        "filename": "beaconops_esp32c3.epro",
        "repo": "ByCoCandy/BeaconOps",
        "url": "https://github.com/ByCoCandy/BeaconOps",
        "category": "Wireless / ESP32-C3",
    },
    {
        "slug": "robo2024_linefollower",
        "filename": "robo2024_linefollower.epro",
        "repo": "PeterLinuxOSS/robo2024-linefollower",
        "url": "https://github.com/PeterLinuxOSS/robo2024-linefollower",
        "category": "Robotics / Sensor Array",
    },
    {
        "slug": "esp32s3_epaper",
        "filename": "esp32s3_epaper.epro2",
        "repo": "sunrise690/esp32s3-epaper-deskcard",
        "url": "https://github.com/sunrise690/esp32s3-epaper-deskcard",
        "category": "Display / ESP32-S3",
    },
    {
        "slug": "ip5310_powerbank",
        "filename": "ip5310_powerbank.epro2",
        "repo": "Prateek-elec/ip5310-power-bank-module",
        "url": "https://github.com/Prateek-elec/ip5310-power-bank-module",
        "category": "Power / BMS",
    },
]

CURATED_OSHW_REPOS = [
    {"repo": "ByCoCandy/buddy", "branch": "main", "desc": "ESP32-C3 Desktop Buddy (OSHWHub)"},
    {"repo": "My-user04/Origin", "branch": "main", "desc": "Mecanum Chassis & Turret Robot (OSHWHub)"},
    {"repo": "SakuraHop/explorer-eod-rescue-robot", "branch": "main", "desc": "EOD Rescue Robot Power Board (OSHWHub)"},
    {"repo": "yagami-light7/2025_TI_electronic_source_A", "branch": "main", "desc": "2025 TI Cup A Power/Sampling (OSHWHub)"},
    {"repo": "martin-ger/esp32_ethernet_router", "branch": "master", "desc": "ESP32-C3 W5500 Ethernet Router"},
    {"repo": "disnox/AxDr_L", "branch": "main", "desc": "FOC Motor Driver AxDr_L (OSHWHub)"},
]

SEARCH_QUERIES = [
    "extension:epro2",
    "extension:epro",
    "epro2 easyeda pcb",
    "epro lceda stm32",
    "epro2 esp32",
    "epro2 can motor usb",
]


def _gh_get(url: str) -> Any:
    headers = {
        "User-Agent": "eprj3-jigcraft-benchmark/1.0",
        "Accept": "application/vnd.github+json",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except Exception as exc:
            last_exc = exc
            time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _download_bytes(url: str) -> bytes:
    headers = {"User-Agent": "eprj3-jigcraft-benchmark/1.0"}
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except Exception as exc:
            last_exc = exc
            time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _is_valid_pcb_archive(path: Path) -> tuple[bool, str]:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            has_pcb = any(n.lower().endswith((".epcb", ".epcb2", ".epru")) for n in names)
            if not has_pcb:
                return False, "no_pcb_member"
    except Exception as exc:
        return False, f"bad_zip:{exc}"
    try:
        dut = extract_from_eprj3(path)
        if not dut.pads or len(dut.pads) < 4:
            return False, f"too_few_pads:{len(dut.pads)}"
        if dut.outline.width_mm < 5.0 or dut.outline.height_mm < 5.0:
            return False, f"tiny_outline:{dut.outline.width_mm}x{dut.outline.height_mm}"
        return True, f"{dut.outline.width_mm:.1f}x{dut.outline.height_mm:.1f}mm pads={len(dut.pads)}"
    except Exception as exc:
        return False, f"extract_fail:{exc}"


def _find_epro_files_in_repo(repo: str, default_branch: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    try:
        tree = _gh_get(
            f"https://api.github.com/repos/{repo}/git/trees/{urllib.parse.quote(default_branch)}?recursive=1"
        )
        for item in tree.get("tree", []):
            p = item.get("path", "")
            sz = int(item.get("size", 0) or 0)
            if p.lower().endswith((".epro", ".epro2")) and 15_000 <= sz <= 15_000_000:
                raw_url = (
                    f"https://raw.githubusercontent.com/{repo}/"
                    f"{urllib.parse.quote(default_branch)}/{urllib.parse.quote(p)}"
                )
                found.append({"path": p, "raw_url": raw_url, "size": str(sz)})
    except Exception as exc:
        print(f"  [skip repo tree {repo}] {exc}")
    return found


def main() -> int:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = []
    seen_repos = {b["repo"].lower() for b in EXISTING_BOARDS}

    for b in EXISTING_BOARDS:
        p = CORPUS_DIR / b["filename"]
        if p.exists():
            ok, info = _is_valid_pcb_archive(p)
            manifest.append({**b, "valid": ok, "info": info, "size_bytes": p.stat().st_size})
            print(f"[existing] {b['filename']}: {ok} ({info})")

    # Also keep any already-fetched extra boards in manifest if re-run
    existing_files = {b["filename"] for b in manifest}
    if MANIFEST_PATH.exists():
        try:
            prev = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            for item in prev:
                fn = item.get("filename", "")
                if fn and fn not in existing_files and (CORPUS_DIR / fn).exists():
                    ok, info = _is_valid_pcb_archive(CORPUS_DIR / fn)
                    if ok:
                        manifest.append({**item, "valid": ok, "info": info})
                        existing_files.add(fn)
                        if item.get("repo"):
                            seen_repos.add(item["repo"].lower())
                        print(f"[prev-fetched] {fn}: {ok} ({info})")
        except Exception:
            pass

    target_total = 17
    if len(manifest) >= target_total:
        MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Already have {len(manifest)} valid boards!")
        return 0

    candidate_repos: list[dict[str, str]] = []
    for item in CURATED_OSHW_REPOS:
        if item["repo"].lower() in seen_repos:
            continue
        branch = item["branch"]
        try:
            meta = _gh_get(f"https://api.github.com/repos/{item['repo']}")
            branch = meta.get("default_branch", branch)
        except Exception:
            pass
        candidate_repos.append(
            {
                "repo": item["repo"],
                "branch": branch,
                "desc": item["desc"],
                "url": f"https://github.com/{item['repo']}",
            }
        )
    repo_queries = [] if len(candidate_repos) >= (target_total - len(manifest)) else [
        "epro2",
        "epro easyeda",
        "lceda pcb",
        "oshwhub",
    ]
    for q in repo_queries:
        if len(candidate_repos) >= 60:
            break
        url = (
            "https://api.github.com/search/repositories?"
            + urllib.parse.urlencode({"q": q, "sort": "stars", "order": "desc", "per_page": 30})
        )
        try:
            data = _gh_get(url)
            for item in data.get("items", []):
                full = item.get("full_name", "")
                if not full or full.lower() in seen_repos:
                    continue
                if any(c["repo"].lower() == full.lower() for c in candidate_repos):
                    continue
                candidate_repos.append(
                    {
                        "repo": full,
                        "branch": item.get("default_branch", "main"),
                        "desc": (item.get("description") or "")[:100],
                        "url": item.get("html_url", f"https://github.com/{full}"),
                    }
                )
            time.sleep(0.8)
        except urllib.error.HTTPError as exc:
            print(f"[search http {exc.code}] {q}: {exc.reason}")
            time.sleep(2.0)
        except Exception as exc:
            print(f"[search err] {q}: {exc}")

    print(f"Found {len(candidate_repos)} candidate repos to inspect...")
    added = 0
    for cand in candidate_repos:
        if len(manifest) >= target_total:
            break
        repo = cand["repo"]
        files = _find_epro_files_in_repo(repo, cand["branch"])
        if not files:
            continue
        for fmeta in files[:2]:
            ext = Path(fmeta["path"]).suffix.lower()
            slug = (
                repo.split("/")[-1]
                .lower()
                .replace("-", "_")
                .replace(".", "_")
            )
            slug = "".join(ch for ch in slug if ch.isalnum() or ch == "_")[:26]
            filename = f"{slug}{ext}"
            if filename in existing_files:
                continue
            dest = CORPUS_DIR / filename
            print(f"Downloading {repo}/{fmeta['path']} -> {dest.name} ...")
            try:
                blob = _download_bytes(fmeta["raw_url"])
                dest.write_bytes(blob)
                ok, info = _is_valid_pcb_archive(dest)
                if ok:
                    print(f"  [PASS] {dest.name}: {info}")
                    manifest.append(
                        {
                            "slug": slug,
                            "filename": filename,
                            "repo": repo,
                            "url": cand["url"],
                            "source_path": fmeta["path"],
                            "category": cand["desc"] or "GitHub OSHW",
                            "valid": True,
                            "info": info,
                            "size_bytes": len(blob),
                        }
                    )
                    existing_files.add(filename)
                    seen_repos.add(repo.lower())
                    added += 1
                    break
                else:
                    print(f"  [REJECT] {dest.name}: {info}")
                    dest.unlink(missing_ok=True)
            except Exception as exc:
                print(f"  [DL FAIL] {repo}: {exc}")
                dest.unlink(missing_ok=True)

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nManifest saved to {MANIFEST_PATH}: total={len(manifest)} boards (newly added={added})")
    return 0 if len(manifest) >= 10 else 1


if __name__ == "__main__":
    sys.exit(main())

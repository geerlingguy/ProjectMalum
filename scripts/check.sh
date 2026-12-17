#!/usr/bin/env bash
# Unified local & CI verification entrypoint for Project Malum.
# Runs entirely on a Linux host without proprietary Apple binaries.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

# Explicit dependency preflight contract
REQUIRED_TOOLS=(
    python3
    clang++
    ld.lld
    llvm-objcopy
    llvm-nm
    aarch64-linux-gnu-gcc
    aarch64-linux-gnu-objcopy
    aarch64-linux-gnu-readelf
)
MISSING_TOOLS=()
for tool in "${REQUIRED_TOOLS[@]}"; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        MISSING_TOOLS+=("$tool")
    fi
done
if [ "${#MISSING_TOOLS[@]}" -gt 0 ]; then
    echo "ERROR: missing required toolchain binaries: ${MISSING_TOOLS[*]}" >&2
    exit 1
fi

TMP_WORK="$(mktemp -d "${TMPDIR:-/tmp}/malum-check.XXXXXX")"
trap 'rm -rf "$TMP_WORK"' EXIT

echo "=== [1/8] Repository hygiene, secret, binary & portability audit ==="
python3 scripts/audit_repo.py

echo "=== [2/8] Git whitespace & conflict marker check (working tree + commit range) ==="
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git diff --check
    DIFF_BASE="${MALUM_DIFF_BASE:-}"
    if [ -n "$DIFF_BASE" ] && ! git cat-file -e "${DIFF_BASE}^{commit}" 2>/dev/null; then
        DIFF_BASE=""
    fi
    if [ -z "$DIFF_BASE" ] && git rev-parse --verify origin/main >/dev/null 2>&1; then
        DIFF_BASE="$(git merge-base origin/main HEAD || true)"
    fi
    if [ -n "$DIFF_BASE" ] && [ "$DIFF_BASE" != "$(git rev-parse HEAD)" ]; then
        echo "[DIFF] Checking committed range ${DIFF_BASE:0:10}..HEAD"
        git diff --check "${DIFF_BASE}..HEAD"
    fi
else
    echo "[SKIP] Not inside a git worktree"
fi

echo "=== [3/8] Python static lint (ruff) ==="
if command -v ruff >/dev/null 2>&1; then
    ruff check malum-kext malum-xlate malum-metal malum-air2v3d malum-bmc scripts tests
elif [ -n "${CI:-}" ]; then
    echo "ERROR: ruff is required in CI" >&2
    exit 1
else
    echo "[SKIP] ruff not installed locally"
fi

echo "=== [4/8] C/C++/ObjC formatting check on changed lines (clang-format) ==="
if command -v clang-format >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    DIFF_BASE="${MALUM_DIFF_BASE:-}"
    if [ -n "$DIFF_BASE" ] && ! git cat-file -e "${DIFF_BASE}^{commit}" 2>/dev/null; then
        DIFF_BASE=""
    fi
    if [ -z "$DIFF_BASE" ] && git rev-parse --verify origin/main >/dev/null 2>&1; then
        DIFF_BASE="$(git merge-base origin/main HEAD || true)"
    fi
    if [ -n "$DIFF_BASE" ]; then
        python3 - "$DIFF_BASE" <<'PY'
import re, subprocess, sys
from pathlib import Path

base = sys.argv[1]
diff = subprocess.check_output(
    ["git", "diff", "-U0", "--diff-filter=ACMR", base, "--", "*.c", "*.cc", "*.cpp", "*.h", "*.hpp", "*.m", "*.mm"],
    text=True,
)
cur_file = None
ranges: dict[str, list[str]] = {}
for line in diff.splitlines():
    if line.startswith("+++ b/"):
        f = line[6:]
        if re.match(r"^(malum-kext|malum-xlate|malum-metal|malum-air2v3d)/", f) and not re.search(
            r"(v3d_packet_v71_pack|v3d71_shaders_gen)\.h$", f
        ):
            cur_file = f
        else:
            cur_file = None
    elif cur_file and line.startswith("@@ "):
        m = re.search(r"\+(\d+)(?:,(\d+))?", line)
        if m:
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count > 0:
                ranges.setdefault(cur_file, []).append(f"{start}:{start + count - 1}")

if not ranges:
    print("[FMT] No changed active C/C++/ObjC lines in range")
    sys.exit(0)

failed = False
for f, rlist in sorted(ranges.items()):
    if not Path(f).is_file():
        continue
    cmd = ["clang-format", "--dry-run", "--Werror", "--style=file"]
    for r in rlist:
        cmd.append(f"--lines={r}")
    cmd.append(f)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        failed = True
    else:
        print(f"[FMT] PASS {f} ({', '.join(rlist)})")

if failed:
    sys.exit(1)
PY
    fi
elif [ -n "${CI:-}" ]; then
    echo "ERROR: clang-format is required in CI" >&2
    exit 1
else
    echo "[SKIP] clang-format or git unavailable"
fi

echo "=== [5/8] Deterministic Python unit & mutation tests ==="
python3 -m unittest discover -s tests -v

echo "=== [6/8] Freestanding AArch64 EL2 micro-hypervisor build (-Werror, zero RWX) ==="
EL2_MAX_BYTES=10944
for target in pi5 qemu altra; do
    extra_defs=()
    if [ "$target" = "pi5" ]; then
        extra_defs=(-DTARGET_PI5)
    elif [ "$target" = "altra" ]; then
        extra_defs=(-DTARGET_ALTRA -static -no-pie)
    fi
    aarch64-linux-gnu-gcc -ffreestanding -nostdlib -Os -Wall -Wextra -Werror \
        -mcpu=cortex-a76 ${extra_defs[@]+"${extra_defs[@]}"} \
        -Wl,--build-id=none -Wl,--fatal-warnings -Wl,-T,malum-xlate/malum_el2.ld \
        malum-xlate/malum_el2.S malum-xlate/malum_el2.c \
        -o "$TMP_WORK/malum_el2_${target}.elf"
    if aarch64-linux-gnu-readelf -lW "$TMP_WORK/malum_el2_${target}.elf" | grep -E 'LOAD.*RWE'; then
        echo "ERROR: EL2 ${target} ELF contains an RWX LOAD segment!" >&2
        exit 1
    fi
    aarch64-linux-gnu-objcopy -O binary \
        "$TMP_WORK/malum_el2_${target}.elf" "$TMP_WORK/malum_el2_${target}.bin"
    sz="$(wc -c < "$TMP_WORK/malum_el2_${target}.bin")"
    echo "[EL2-${target}] built ${sz} bytes (slot limit ${EL2_MAX_BYTES} bytes, zero RWX segments)"
    if [ "$sz" -gt "$EL2_MAX_BYTES" ]; then
        echo "ERROR: EL2 ${target} binary (${sz} B) exceeds slot limit (${EL2_MAX_BYTES} B)" >&2
        exit 1
    fi
done

echo "=== [7/8] Freestanding C++20 malum-kext cross-compile (-Werror, synthetic KPI) ==="
python3 malum-kext/build_malum_kext.py \
    --compile-only \
    --synthetic-kpi \
    --build-dir "$TMP_WORK/kext"
if [ -e "$TMP_WORK/kext/pi5_kext_rx.bin" ] || [ -e "$TMP_WORK/kext/pi5_kext_rw.bin" ] || [ -e "$TMP_WORK/kext/pi5_kext.elf" ]; then
    echo "ERROR: synthetic KPI build emitted deployable binary artifact!" >&2
    exit 1
fi

echo "=== [8/8] Optional malum-air2v3d CMake + CTest (requires MESA_BUILD_DIR) ==="
if [ -n "${MESA_BUILD_DIR:-}" ] && [ -d "${MESA_BUILD_DIR}" ]; then
    BUILD_DIR="$TMP_WORK/air2v3d" bash malum-air2v3d/build_air2v3d.sh
else
    echo "[SKIP] MESA_BUILD_DIR not set; skipping malum-air2v3d LLVM/Mesa CTest"
fi

echo "=== Project Malum verification PASSED ==="

# -*- coding: utf-8 -*-
"""
隔离测试统一入口：一键跑全部离线测试（临时 DB + mock，不依赖真实
DB/密钥/外网）。用法：python tests/run_all.py [子串过滤]
每个测试文件独立子进程运行（隔离全局状态），任一失败退出码非 0。
不包含 test_acceptance.py / test_feed_pagination.py（依赖真实环境，
仅本机验收）；Feed 分页由合成隔离版覆盖。
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = [
    "tests/test_p1_reliability.py",
    "tests/test_sources_batch1.py",
    "tests/test_sources_batch2.py",
    "tests/test_ai_layer.py",
    "tests/test_feed_pagination_isolated.py",
]


def main():
    flt = sys.argv[1] if len(sys.argv) > 1 else ""
    selected = [t for t in TESTS if flt in t]
    if not selected:
        print(f"没有匹配 '{flt}' 的隔离测试，可选：{TESTS}")
        return 2
    env = dict(os.environ, RADAR_DISABLE_BACKGROUND="1")
    failed = []
    for t in selected:
        print(f"\n===== {t} =====")
        r = subprocess.run([sys.executable, t], cwd=ROOT, env=env)
        if r.returncode != 0:
            failed.append(t)
    print("\n===== 汇总 =====")
    for t in selected:
        print(f"  {'✗ FAIL' if t in failed else '✓ PASS'}  {t}")
    if failed:
        print(f"{len(failed)}/{len(selected)} 个测试文件失败")
        return 1
    print(f"全部 {len(selected)} 个隔离测试文件通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())

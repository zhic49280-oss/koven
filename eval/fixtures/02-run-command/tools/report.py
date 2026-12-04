"""从 seed.txt 取词，生成 out/report.txt（带编号的行）。"""

import pathlib
import sys


def main(argv):
    count = int(argv[1]) if len(argv) > 1 else 1
    seed = pathlib.Path("seed.txt").read_text(encoding="utf-8").strip().splitlines()
    lines = [f"{index + 1}: {seed[index % len(seed)]}" for index in range(count)]
    out = pathlib.Path("out")
    out.mkdir(exist_ok=True)
    (out / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {count} lines to out/report.txt")


if __name__ == "__main__":
    main(sys.argv)

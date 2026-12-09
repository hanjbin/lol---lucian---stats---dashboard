"""전수 평가 표를 만들고 정규화 기준(data/score_normalizers.json)을 갱신한다.

사용법: .venv/bin/python scripts/exhaustive_table.py [--processes 16]

- 탐색 후보 전체(신발 7종 × 코어 조합) × 실질 룬 페이지 374종 × 상대 유형 4종 (16코어 PC에서 약 10분).
- 표는 .cache/exhaustive/table_<지문>.npz 에 저장 (크기가 커서 커밋하지 않음, scripts/validate_agent.py가 재사용).
- 데이터나 시뮬레이션 코드가 바뀌면(지문이 달라지면) 다시 실행해야 한다.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.scoring import NORMALIZERS_PATH  # noqa: E402
from app.agent.table import build_table, default_table_path  # noqa: E402


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="전수 평가 표와 정규화 기준 생성")
    parser.add_argument("--processes", type=int, default=None)
    args = parser.parse_args(argv)

    start = time.perf_counter()

    def progress(done: int, total: int) -> None:
        if done % 10 == 0 or done == total:
            elapsed = time.perf_counter() - start
            print(f"  룬 페이지 {done}/{total} ({elapsed:.0f}초, 남은 예상 {elapsed / done * (total - done):.0f}초)",
                  flush=True)

    table = build_table(processes=args.processes, progress=progress)
    path = default_table_path(table.fingerprint)
    table.save(path)
    table.normalizers().save(NORMALIZERS_PATH)
    sets = sum(len(v) for v in table.sets.values())
    print(f"구성 {sets}개 × 룬 {len(table.page_keys)}종 × 상대 {len(table.type_ids)}종, "
          f"{time.perf_counter() - start:.0f}초. 표: {path}  기준: {NORMALIZERS_PATH}")


if __name__ == "__main__":
    main()

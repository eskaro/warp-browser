"""Сборка фильтров в ОТДЕЛЬНОМ процессе: python -m warp.abp_build <cache_dir> <out_dir>.
Так тяжёлая работа (разбор списков, JSON) не отнимает процессор у интерфейса браузера."""
import json
import os
import sys

from . import abp


def main():
    cache_dir, out_dir = sys.argv[1], sys.argv[2]
    try:
        os.nice(12)  # фоновый приоритет
    except OSError:
        pass
    os.makedirs(out_dir, exist_ok=True)
    chunks = abp.chunk(abp.build_from_cache(cache_dir))
    for i, c in enumerate(chunks):
        with open(os.path.join(out_dir, f"chunk-{i}.json"), "w", encoding="utf-8") as f:
            json.dump(c, f)
    print(len(chunks))


if __name__ == "__main__":
    main()

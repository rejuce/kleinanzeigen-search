#!/usr/bin/env python3
"""Re-fetch detail pages for items missing seller info / description.

Usage: python3 scripts/re_enrich.py data/rtx4060ti_16gb.json data/rtx5060ti_16gb.json

Uses the mobile page variant (stable, lightweight) and resolves seller account
age per unique userId via /s-bestandsliste.html?userId=<id>.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kleinanzeigen.fetcher import Fetcher
from kleinanzeigen.parser import parse_detail_page, parse_seller_profile


def main(paths):
    for p in paths:
        path = Path(p)
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data["items"]

        # 1) detail pages for items missing description (mobile variant)
        todo = [it for it in items if not it.get("full_description")]
        print(f"{path.name}: {len(todo)}/{len(items)} items need detail refresh", flush=True)
        if todo:
            f = Fetcher(min_delay=2.5, max_delay=4.0, verbose=True, mobile=True)
            try:
                for it in todo:
                    try:
                        html = f.get(it["url"])
                    except Exception as exc:
                        it["detail_error"] = str(exc)
                        continue
                    d = parse_detail_page(html)
                    for k in ("seller_name", "seller_type", "active_since", "user_id"):
                        if d.get(k) and not it.get(k):
                            it[k] = d[k]
                    if d.get("full_description") and not it.get("full_description"):
                        it["full_description"] = d["full_description"]
            finally:
                f.close()

        # 2) seller profiles for unique userIds missing account age
        need = sorted({it["user_id"] for it in items
                       if it.get("user_id") and not it.get("active_since")})
        print(f"{path.name}: {len(need)} unique sellers need profile fetch", flush=True)
        if need:
            f = Fetcher(min_delay=2.5, max_delay=4.0, verbose=False, mobile=True)
            cache = {}
            try:
                for uid in need:
                    try:
                        ph = f.get(f"https://www.kleinanzeigen.de/s-bestandsliste.html?userId={uid}")
                        cache[uid] = parse_seller_profile(ph)
                    except Exception:
                        cache[uid] = {}
            finally:
                f.close()
            for it in items:
                uid = it.get("user_id")
                prof = cache.get(uid) or {}
                if prof.get("active_since") and not it.get("active_since"):
                    it["active_since"] = prof["active_since"]
                if prof.get("seller_type") and not it.get("seller_type"):
                    it["seller_type"] = prof["seller_type"]

        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        ok_age = sum(1 for it in items if it.get("active_since"))
        ok_desc = sum(1 for it in items if it.get("full_description"))
        print(f"{path.name}: saved; {ok_age}/{len(items)} seller age, {ok_desc}/{len(items)} descriptions", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])

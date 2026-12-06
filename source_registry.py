"""有效来源注册表：当前入口可用，不等于行情或文章数值已核验。"""
import json
from pathlib import Path
from datetime import datetime, timezone

CONFIG = Path(__file__).parent / "data" / "source_registry.json"
VALID_STATES = {"public_page", "browser_verified_link"}


def config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def configured_media():
    return [dict(x) for x in config().get("media", []) if x.get("enabled") is True]


def allowed_domains():
    return {x["domain"] for x in configured_media()}


def removed_sources():
    return config().get("removed", [])


def automatic_history_enabled():
    return config().get("investing_history_auto_enabled") is True


def spdr_enabled():
    return config().get("spdr_auto_enabled") is True


def browser_evidence_valid(item, now=None):
    now = now or datetime.now(timezone.utc)
    ev = item.get("browser_evidence", {})
    try:
        day = datetime.fromisoformat(ev.get("checked_at", "").replace("Z", "+00:00"))
        age = (now - day).total_seconds()
    except (ValueError, TypeError):
        return False
    return (day.tzinfo is not None and 0 <= age <= 86400 and ev.get("http_status") == 200
            and ev.get("readable_financial_text") is True and ev.get("text_length", 0) > 200)


def sanitize_media(result):
    """旧缓存/运行时故障不得把已移除的来源重新展示为有效。"""
    out = dict(result)
    allowed = allowed_domains()
    out["catalog"] = [x for x in result.get("catalog", [])
                      if x.get("domain") in allowed and x.get("status") in VALID_STATES]
    out["removed"] = removed_sources() + result.get("excluded", [])
    return out

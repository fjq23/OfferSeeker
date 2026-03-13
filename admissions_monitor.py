#!/usr/bin/env python3
from __future__ import annotations

import base64
import csv
import html
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse, urlunparse

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright
except ImportError:
    PlaywrightTimeoutError = Exception
    sync_playwright = None

try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
except ImportError:
    Credentials = None
    build = None


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
STATE_FILE = DATA_DIR / "history.json"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
PROXY_ENV_KEYS = {
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
}


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


REQUEST_DELAY_SECONDS = 2.0
SEARCH_RESULTS_LIMIT = env_int("SEARCH_RESULTS_LIMIT", 5)
BING_WAIT_MS = env_int("BING_WAIT_MS", 2500)
BING_SCROLL_STEPS = env_int("BING_SCROLL_STEPS", 2)
BING_SCROLL_PAUSE_MS = env_int("BING_SCROLL_PAUSE_MS", 800)
BING_MAX_PAGES = env_int("BING_MAX_PAGES", 2)
DETAIL_WAIT_MS = env_int("DETAIL_WAIT_MS", 2200)
DETAIL_TEXT_LIMIT = env_int("DETAIL_TEXT_LIMIT", 6000)

QUERIES = [
    "中科院 AI 老师 课题组 招收实习生",
    "中科院 AI 课题组 科研助理",
    "国科大 AI 老师 课题组 招收实习生",
    "国科大 AI 课题组 科研助理 RA",
    "深圳先进院 AI 老师 课题组 实习生",
    "深圳先进院 AI 课题组 科研助理",
    "中科院深圳先进技术研究院 AI 老师 课题组 实习",
    "清华大学深圳国际研究生院 AI 老师 课题组 实习生",
    "清华深研院 AI 老师 课题组 招收实习生",
    "清华深研院 AI 课题组 科研助理",
    "深研院 AI 老师 课题组 招募实习生",
    "深研院 AI 实验室 RA 实习生",
]

INSTITUTION_KEYWORDS = [
    "国科大",
    "中国科学院大学",
    "深圳先进院",
    "深圳先进技术研究院",
    "中科院深圳先进技术研究院",
    "中国科学院深圳先进技术研究院",
    "清华大学深圳国际研究生院",
    "清华深研院",
    "深研院",
]
RECRUITMENT_KEYWORDS = [
    "招生",
    "招收",
    "招聘",
    "招募",
    "招人",
    "诚招",
    "实习",
    "实习生",
    "科研助理",
    "研究助理",
    "助研",
    "ra",
]
GROUP_KEYWORDS = [
    "老师",
    "导师",
    "课题组",
    "实验室",
    "lab",
    "pi",
]
DEGREE_KEYWORDS = ["博士", "硕士", "研究生", "直博", "推免"]
AI_KEYWORDS = [
    "ai",
    "人工智能",
    "机器学习",
    "深度学习",
    "计算机视觉",
    "视觉",
    "nlp",
    "自然语言处理",
    "多模态",
    "大模型",
    "机器人",
    "自动化",
]

SCHOOL_ALIASES = {
    "中国科学院大学": ["中国科学院大学", "国科大"],
    "中国科学院深圳先进技术研究院": [
        "中国科学院深圳先进技术研究院",
        "中科院深圳先进技术研究院",
        "深圳先进技术研究院",
        "深圳先进院",
    ],
    "清华大学深圳国际研究生院": [
        "清华大学深圳国际研究生院",
        "清华深研院",
        "深研院",
    ],
}

DETAIL_MARKERS = [
    "招收",
    "招聘",
    "招募",
    "实习",
    "实习生",
    "科研助理",
    "研究助理",
    "助研",
    "ra",
    "联系",
    "邮箱",
    "微信",
    "qq",
    "研究方向",
    "研究内容",
]

COMMON_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
    "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
    "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    "程嵇邢滑裴陆荣翁荀羊於惠甄曲家封储靳焦牧隗山谷车侯宓蓬全郗班仰秋"
    "仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎薄印宿白怀蒲邰"
    "从鄂索咸籍赖卓蔺屠蒙池乔阳郁胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰"
    "郦雍璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼"
    "容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔"
    "隆师巩厍聂晁勾敖融冷訾辛阚简饶曾沙乜养鞠须丰巢关蒯相查后荆红游竺权"
    "逯盖益桓公仉督岳帅缑亢况后有琴归海晋楚闫法汝鄢涂钦岳帅"
)
DOUBLE_SURNAMES = (
    "欧阳",
    "司马",
    "上官",
    "诸葛",
    "夏侯",
    "东方",
    "独孤",
    "南宫",
    "尉迟",
    "长孙",
    "慕容",
    "司徒",
    "令狐",
    "皇甫",
)

RECRUITMENT_PATTERNS = [
    r"招生",
    r"招收",
    r"招聘",
    r"招募",
    r"招人",
    r"诚招",
    r"实习",
    r"实习生",
    r"科研助理",
    r"研究助理",
    r"助研",
    r"(?<![a-z])ra(?![a-z])",
    r"推免",
    r"保研",
    r"夏令营",
    r"申请考核",
    r"联培",
    r"直博",
    r"博士生",
    r"硕士生",
    r"研究生",
    r"复试",
    r"调剂",
    r"录取",
    r"实施细则",
    r"招生简章",
    r"招生公告",
    r"招生通知",
    r"报名通知",
    r"启事",
    r"招\d{2}(?:博士|硕士)",
    r"招(?:博士|硕士|博后|phd|master)",
]

NEGATIVE_PATTERNS = [
    r"有什么区别",
    r"怎么选",
    r"怎么样[?？]?$",
    r"求推荐",
    r"求助",
    r"如何看待",
    r"为什么",
    r"关系是什么",
    r"来自哪里",
    r"需要哪些条件",
    r"攻略",
    r"辅导班",
    r"经验",
    r"面经",
    r"上岸",
    r"择校",
    r"好考吗",
    r"难吗",
    r"强院",
    r"值不值得",
    r"实习体验",
    r"实习经历",
    r"实习日常",
    r"打卡",
]

PLATFORMS = ("zhihu", "xiaohongshu")


@dataclass
class Candidate:
    platform: str
    source: str
    query: str
    title: str
    url: str
    snippet: str
    score: int
    matched_terms: list[str]
    teacher: str = ""
    school: str = ""
    contact: str = ""
    research_direction: str = ""
    details: str = ""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(message: str) -> None:
    print(message, flush=True)


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def unique_texts(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for value in values:
        normalized = normalize_text(value)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        items.append(normalized)
    return items


def join_values(values: Iterable[str], sep: str = " | ") -> str:
    return sep.join(unique_texts(values))


def merge_pipe_values(existing: str, new: str) -> str:
    return join_values([*(existing.split(" | ") if existing else []), *(new.split(" | ") if new else [])])


def split_text_lines(text: str) -> list[str]:
    lines = []
    for raw_line in re.split(r"[\r\n]+", text or ""):
        line = normalize_text(raw_line)
        if line:
            lines.append(line)
    return lines


def has_recruitment_signal(text: str) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in RECRUITMENT_PATTERNS)


def has_negative_signal(text: str) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in NEGATIVE_PATTERNS)


def contains_keyword(text: str, keywords: Iterable[str]) -> str | None:
    lowered = text.lower()
    for keyword in keywords:
        if keyword.lower() in lowered:
            return keyword
    return None


def title_is_noise(title: str) -> bool:
    lowered = title.lower()
    if lowered.endswith(("?", "？")):
        return True
    if has_negative_signal(title):
        return True
    noise_patterns = [
        r"^请问",
        r"^如何看待",
        r"^保研到.+需要哪些条件",
        r"^.+联培怎么样",
        r"^.+读研怎么样",
        r"^.+生源都来自哪里",
    ]
    return any(re.search(pattern, title, re.IGNORECASE) for pattern in noise_patterns)


def looks_like_url(text: str) -> bool:
    lowered = text.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def extract_school(text: str) -> str:
    best_match = ""
    best_canonical = ""
    lowered = (text or "").lower()
    for canonical, aliases in SCHOOL_ALIASES.items():
        for alias in aliases:
            if alias.lower() in lowered and len(alias) > len(best_match):
                best_match = alias
                best_canonical = canonical
    return best_canonical


def teacher_name_is_plausible(name: str) -> bool:
    value = normalize_text(name)
    if not value:
        return False
    noise_tokens = ("课题组", "实验室", "老师", "导师", "同学", "方向", "招生", "实习")
    return not any(token in value for token in noise_tokens)


def trim_teacher_prefix(prefix: str) -> str:
    value = normalize_text(prefix)
    value = re.sub(r"(?:中国科学院|中国科学院大学|清华大学|深圳国际研究生院)$", "", value)
    value = re.sub(r"(?:先进技术研究院|先进院|深研院|研究院|研究所|学院|大学|学校|实验室|课题组)$", "", value)
    return value


def candidate_teacher_name(prefix: str) -> str:
    value = trim_teacher_prefix(prefix)
    if not value:
        return ""

    for surname in DOUBLE_SURNAMES:
        if value.endswith(surname) and len(value) == len(surname):
            return surname if teacher_name_is_plausible(surname) else ""
        if value.endswith(surname) and len(value) > len(surname):
            name = value[-(len(surname) + 1) :]
            return name if teacher_name_is_plausible(name) else ""
        if len(value) >= len(surname) + 2 and value[-(len(surname) + 2) : -2] == surname:
            name = value[-(len(surname) + 2) :]
            return name if teacher_name_is_plausible(name) else ""

    for length in (3, 2, 1):
        if len(value) < length:
            continue
        candidate = value[-length:]
        if candidate[0] in COMMON_SURNAMES and teacher_name_is_plausible(candidate):
            return candidate
    return ""


def extract_teachers(text: str) -> str:
    candidates: list[str] = []
    patterns = [
        r"([\u4e00-\u9fff]{1,12})\s*(?:老师|导师|教授|研究员|副教授|助理教授|副研究员|pi)",
        r"(?:老师|导师|教授|研究员|副教授|助理教授|副研究员)[:：\s]*([\u4e00-\u9fff]{1,4})",
        r"([A-Z][A-Za-z.\- ]{2,40})\s*(?:Professor|PI|Tutor|Supervisor|老师|导师)",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, text or "", re.IGNORECASE):
            if re.search(r"[\u4e00-\u9fff]", match):
                name = candidate_teacher_name(match)
                if name:
                    candidates.append(name)
            elif teacher_name_is_plausible(match):
                candidates.append(match)
    return join_values(candidates)


def extract_contacts(text: str) -> str:
    matches: list[str] = []
    for email in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text or ""):
        matches.append(email)
    for phone in re.findall(r"(?<!\d)(1[3-9]\d{9})(?!\d)", text or ""):
        matches.append(phone)
    for label, value in re.findall(
        r"(微信|vx|wx|wechat|WeChat|QQ|qq)[:：\s-]*([A-Za-z][A-Za-z0-9_-]{4,24}|[1-9]\d{4,11})",
        text or "",
    ):
        matches.append(f"{label}:{value}")
    return join_values(matches)


def extract_research_direction(text: str) -> str:
    results: list[str] = []
    patterns = [
        r"(?:研究方向|研究内容|研究兴趣|课题方向|主要方向|方向包括)[：:\s]*(.{4,120}?)(?:[。；;\n]|$)",
        r"(?:方向为|方向包括|从事|聚焦于|聚焦|关注|研究)[：:\s]*(.{4,120}?)(?:[。；;\n]|$)",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, text or "", re.IGNORECASE):
            cleaned = normalize_text(match)
            cleaned = re.sub(r"^(?:方向为|为|包括|主要为)\s*", "", cleaned, flags=re.IGNORECASE)
            if cleaned and any(keyword.lower() in cleaned.lower() for keyword in AI_KEYWORDS):
                results.append(cleaned)

    for line in split_text_lines(text):
        if any(keyword.lower() in line.lower() for keyword in AI_KEYWORDS):
            if any(marker in line for marker in ("研究方向", "研究内容", "方向", "研究", "聚焦", "关注")):
                results.append(line)

    deduped: list[str] = []
    for item in unique_texts(results):
        if any(item in existing or existing in item for existing in deduped):
            continue
        deduped.append(item)
    return join_values(deduped[:3])


def extract_other_details(text: str, title: str, snippet: str) -> str:
    details: list[str] = []
    for line in split_text_lines(text):
        if line == title or line == snippet:
            continue
        if any(marker.lower() in line.lower() for marker in DETAIL_MARKERS):
            details.append(line)
        if len(details) >= 3:
            break
    if not details and snippet:
        details.append(snippet)
    return join_values(details[:3])


def extract_structured_fields(title: str, snippet: str, body_text: str) -> dict[str, str]:
    text = "\n".join(part for part in (title, snippet, body_text) if part)
    return {
        "teacher": extract_teachers(text),
        "school": extract_school(text),
        "contact": extract_contacts(text),
        "research_direction": extract_research_direction(text),
        "details": extract_other_details(text, title, snippet),
    }


def extract_title_from_snippet(platform: str, snippet: str) -> str:
    text = normalize_text(snippet)
    if not text:
        return ""

    if platform == "xiaohongshu":
        text = re.split(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{2}-\d{2}\b", text, maxsplit=1)[0].strip()
        match = re.search(
            r"^(.{1,80}?(?:招生|招收|招聘|招募|实习|实习生|科研助理|研究助理|助研|ra|"
            r"(?:老师|导师|课题组|实验室).{0,18}(?:招收|招聘|招募|实习|实习生|科研助理|研究助理|助研|ra)|"
            r"(?:招收|招聘|招募|实习|实习生|科研助理|研究助理|助研|ra).{0,18}(?:老师|导师|课题组|实验室)"
            r")(?:[^\s]{0,12})?)",
            text,
            re.IGNORECASE,
        )
        if match:
            return normalize_text(match.group(1))
        return text[:80]

    return text.split(" | ", 1)[0][:120]


def ensure_dirs() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)


def load_state() -> dict[str, dict]:
    if not STATE_FILE.exists():
        return {}
    state: dict[str, dict] = {}
    for item in json.loads(STATE_FILE.read_text(encoding="utf-8")):
        item.setdefault("teacher", "")
        item.setdefault("school", "")
        item.setdefault("contact", "")
        item.setdefault("research_direction", "")
        item.setdefault("details", "")
        state[item["url"]] = item
    return state


def save_state(state: dict[str, dict]) -> None:
    rows = sorted(state.values(), key=lambda item: item["first_seen_at"], reverse=True)
    STATE_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def canonicalize_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    query_pairs = []
    for key, value in parse_qs(parsed.query, keep_blank_values=True).items():
        if key.lower().startswith("utm_"):
            continue
        if key in {"source", "from", "sessionid", "spm"}:
            continue
        query_pairs.extend((key, item) for item in value)
    query = "&".join(f"{quote_plus(key)}={quote_plus(value)}" for key, value in sorted(query_pairs))
    clean = parsed._replace(query=query, fragment="")
    return urlunparse(clean)


def platform_keep_tokens(platform: str) -> tuple[str, ...]:
    if platform == "zhihu":
        return ("/question/", "/answer/", "/p/")
    if platform == "xiaohongshu":
        return ("/explore/", "/discovery/item/")
    raise ValueError(f"Unsupported platform: {platform}")


def platform_site_filter(platform: str) -> str:
    if platform == "zhihu":
        return "site:zhihu.com"
    if platform == "xiaohongshu":
        return "site:xiaohongshu.com"
    raise ValueError(f"Unsupported platform: {platform}")


def bing_search_url(query: str) -> str:
    return (
        "https://www.bing.com/search?"
        + f"q={quote_plus(query)}&setlang=zh-Hans&mkt=zh-CN"
    )


def matches_platform(url: str, platform: str) -> bool:
    host = urlparse(url).netloc.lower()
    if platform == "zhihu":
        return "zhihu.com" in host
    if platform == "xiaohongshu":
        return "xiaohongshu.com" in host
    return False


def score_text(title: str, snippet: str, query_context: str = "") -> tuple[int, list[str]]:
    title_text = normalize_text(title)
    snippet_text = normalize_text(snippet)
    text = normalize_text(f"{title_text} {snippet_text}")
    matched: list[str] = []
    score = 0

    if not text:
        return 0, []

    if title_is_noise(title_text):
        return 0, []

    institution_hit = contains_keyword(text, INSTITUTION_KEYWORDS)
    institution_title_hit = contains_keyword(title_text, INSTITUTION_KEYWORDS)
    if institution_title_hit:
        score += 2
        matched.append(institution_title_hit)
    elif institution_hit:
        score += 1
        matched.append(institution_hit)

    recruitment_title_hit = has_recruitment_signal(title_text)
    recruitment_hit = has_recruitment_signal(text)
    if recruitment_title_hit:
        score += 3
        matched.append("title_recruitment")
    elif recruitment_hit:
        score += 2
        matched.append("recruitment")

    recruitment_keyword_title_hit = contains_keyword(title_text, RECRUITMENT_KEYWORDS)
    recruitment_keyword_hit = contains_keyword(text, RECRUITMENT_KEYWORDS)
    if recruitment_keyword_title_hit and recruitment_keyword_title_hit not in matched:
        score += 2
        matched.append(recruitment_keyword_title_hit)
    elif recruitment_keyword_hit and recruitment_keyword_hit not in matched:
        score += 1
        matched.append(recruitment_keyword_hit)

    group_hit = contains_keyword(text, GROUP_KEYWORDS)
    group_title_hit = contains_keyword(title_text, GROUP_KEYWORDS)
    if group_title_hit:
        score += 2
        matched.append(group_title_hit)
    elif group_hit:
        score += 1
        matched.append(group_hit)

    degree_hit = contains_keyword(text, DEGREE_KEYWORDS)
    if degree_hit:
        score += 1
        matched.append(degree_hit)

    ai_hit = contains_keyword(text, AI_KEYWORDS)
    ai_title_hit = contains_keyword(title_text, AI_KEYWORDS)
    if ai_title_hit:
        score += 2
        matched.append(ai_title_hit)
    elif ai_hit:
        score += 1
        matched.append(ai_hit)

    if has_negative_signal(text) and not recruitment_title_hit:
        return 0, []

    if not institution_hit or not recruitment_hit:
        return 0, []

    if not (group_hit or ai_hit or degree_hit):
        return 0, []

    # Avoid snippet-only false positives from generic Q&A cards.
    if not (recruitment_title_hit or recruitment_keyword_title_hit or group_title_hit or ai_title_hit):
        return 0, []

    if query_context:
        compact_query = normalize_text(query_context).replace(" ", "").lower()
        compact_text = text.replace(" ", "").lower()
        if "课题组" in compact_query and "课题组" in compact_text:
            score += 1
        if "老师" in compact_query and ("老师" in compact_text or "导师" in compact_text):
            score += 1
        if "实习" in compact_query and any(
            token in compact_text for token in ("实习", "实习生", "科研助理", "研究助理", "ra")
        ):
            score += 1

    return score, matched


def proxy_free_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in PROXY_ENV_KEYS}


def chromium_executable_path() -> str | None:
    explicit = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", "").strip()
    if explicit:
        return explicit
    for candidate in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    return None


def decode_bing_target(raw_value: str) -> str:
    value = unquote(raw_value).strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value

    payload = value[2:] if value.startswith("a1") else value
    padding = "=" * (-len(payload) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload + padding).decode("utf-8", errors="ignore")
    except Exception:
        return ""
    if decoded.startswith(("http://", "https://")):
        return decoded
    return ""


def resolve_bing_url(raw_href: str) -> str:
    href = normalize_text(raw_href)
    if not href:
        return ""
    if href.startswith("/"):
        href = urljoin("https://www.bing.com", href)

    parsed = urlparse(href)
    if "bing.com" not in parsed.netloc.lower():
        return canonicalize_url(href)

    for key in ("u", "r"):
        for value in parse_qs(parsed.query).get(key, []):
            decoded = decode_bing_target(value)
            if decoded:
                return canonicalize_url(decoded)
    return canonicalize_url(href)


class BingBrowserSearcher:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self.playwright = None
        self.browser = None
        self.context = None

    def __enter__(self) -> "BingBrowserSearcher":
        if sync_playwright is None:
            raise RuntimeError("Playwright is not installed.")
        self.playwright = sync_playwright().start()
        launch_options = {
            "args": [
                "--no-proxy-server",
                "--proxy-bypass-list=*",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
            "env": proxy_free_env(),
            "headless": self.headless,
        }
        executable_path = chromium_executable_path()
        if executable_path:
            launch_options["executable_path"] = executable_path
        self.browser = self.playwright.chromium.launch(
            **launch_options,
        )
        self.context = self.browser.new_context(
            locale="zh-CN",
            user_agent=USER_AGENT,
        )
        self.context.set_default_timeout(30000)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.context is not None:
            self.context.close()
        if self.browser is not None:
            self.browser.close()
        if self.playwright is not None:
            self.playwright.stop()

    def collect(self) -> list[Candidate]:
        return self.collect_for_queries(QUERIES)

    def collect_for_queries(
        self,
        queries: list[str],
        limit: int = SEARCH_RESULTS_LIMIT,
        platforms: Iterable[str] = PLATFORMS,
    ) -> list[Candidate]:
        collected: list[Candidate] = []
        for platform in platforms:
            for query in queries:
                log(f"[bing] {platform} <- {query}")
                try:
                    collected.extend(self.search(platform, query, limit))
                except Exception as exc:
                    log(f"  bing search failed: {exc}")
                time.sleep(REQUEST_DELAY_SECONDS)
        deduped = dedupe_candidates(collected)
        return self.enrich_candidates(deduped)

    def wait_for_results(self, page) -> None:
        page.wait_for_timeout(BING_WAIT_MS)
        try:
            page.wait_for_selector("li.b_algo h2 a", timeout=7000)
        except PlaywrightTimeoutError:
            pass
        for _ in range(BING_SCROLL_STEPS):
            page.evaluate("window.scrollBy(0, Math.max(window.innerHeight, 900))")
            page.wait_for_timeout(BING_SCROLL_PAUSE_MS)

    def extract_raw_items(self, page) -> list[dict[str, str]]:
        return page.evaluate(
            """
            () => {
              const rows = [];
              const seen = new Set();
              const normalize = (value, limit) =>
                (value || "").replace(/\\s+/g, " ").trim().slice(0, limit);

              for (const node of document.querySelectorAll("li.b_algo")) {
                const anchor = node.querySelector("h2 a[href]");
                if (!anchor) continue;
                const href = normalize(anchor.href || "", 500);
                if (!href || seen.has(href)) continue;
                seen.add(href);
                const snippetNode =
                  node.querySelector(".b_caption p") ||
                  node.querySelector(".b_snippet") ||
                  node.querySelector("p");
                rows.push({
                  href,
                  text: normalize(anchor.innerText || anchor.textContent || "", 200),
                  snippet: normalize(
                    snippetNode?.innerText || snippetNode?.textContent || "",
                    500
                  ),
                });
              }
              return rows;
            }
            """,
        )

    def next_page_url(self, page) -> str | None:
        locator = page.locator("a.sb_pagN").first
        try:
            locator.wait_for(state="attached", timeout=2000)
        except PlaywrightTimeoutError:
            return None
        href = locator.get_attribute("href") or ""
        if not href:
            return None
        return urljoin("https://www.bing.com", href)

    def search(self, platform: str, query: str, limit: int) -> list[Candidate]:
        search_query = f"{platform_site_filter(platform)} {query}"
        keep = platform_keep_tokens(platform)
        page = self.context.new_page()
        results: list[Candidate] = []
        seen_urls: set[str] = set()
        try:
            next_url = bing_search_url(search_query)
            for _ in range(BING_MAX_PAGES):
                page.goto(next_url, wait_until="domcontentloaded", timeout=30000)
                self.wait_for_results(page)
                raw_items = self.extract_raw_items(page)

                for raw_item in raw_items:
                    url = resolve_bing_url(raw_item.get("href", ""))
                    if not url or url in seen_urls or not matches_platform(url, platform):
                        continue
                    if not any(token in url for token in keep):
                        continue
                    seen_urls.add(url)

                    title = normalize_text(raw_item.get("text", ""))
                    snippet = normalize_text(raw_item.get("snippet", ""))[:300]
                    if not title or looks_like_url(title):
                        title = extract_title_from_snippet(platform, snippet) or url

                    score, matched_terms = score_text(title, snippet, query)
                    if not score:
                        continue

                    results.append(
                        Candidate(
                            platform=platform,
                            source="bing",
                            query=query,
                            title=title[:160],
                            url=url,
                            snippet=snippet,
                            score=score,
                            matched_terms=matched_terms,
                        )
                    )
                    if len(results) >= limit:
                        return results

                next_url = self.next_page_url(page)
                if not next_url:
                    break
        finally:
            page.close()

        return results

    def read_detail_text(self, url: str) -> str:
        page = self.context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(DETAIL_WAIT_MS)
            page.evaluate("window.scrollBy(0, Math.max(window.innerHeight, 900))")
            page.wait_for_timeout(600)
            body_text = page.locator("body").inner_text(timeout=5000)
            body_text = re.sub(r"[ \t]+", " ", body_text)
            body_text = re.sub(r"\n{3,}", "\n\n", body_text)
            return body_text.strip()[:DETAIL_TEXT_LIMIT]
        finally:
            page.close()

    def enrich_candidates(self, candidates: list[Candidate]) -> list[Candidate]:
        for candidate in candidates:
            body_text = ""
            try:
                log(f"[detail] {candidate.platform} <- {candidate.url}")
                body_text = self.read_detail_text(candidate.url)
            except Exception as exc:
                log(f"  detail fetch failed: {exc}")

            structured = extract_structured_fields(candidate.title, candidate.snippet, body_text)
            candidate.teacher = structured["teacher"]
            candidate.school = structured["school"]
            candidate.contact = structured["contact"]
            candidate.research_direction = structured["research_direction"]
            candidate.details = structured["details"]
        return candidates


def collect_candidates() -> list[Candidate]:
    if sync_playwright is None:
        log(
            "[bing] Playwright is not installed. Run `pip install -r requirements.txt` "
            "and `playwright install chromium` first."
        )
        return []

    try:
        with BingBrowserSearcher(headless=True) as browser:
            return browser.collect()
    except Exception as exc:
        log(f"[bing] Headless Bing search failed: {exc}")
        return []


def dedupe_candidates(candidates: Iterable[Candidate]) -> list[Candidate]:
    merged: dict[str, Candidate] = {}
    for candidate in candidates:
        existing = merged.get(candidate.url)
        if not existing:
            merged[candidate.url] = candidate
            continue
        if len(candidate.title) > len(existing.title):
            existing.title = candidate.title
        if len(candidate.snippet) > len(existing.snippet):
            existing.snippet = candidate.snippet
        if candidate.source not in existing.source.split(","):
            existing.source = f"{existing.source},{candidate.source}"
        existing.score = max(existing.score, candidate.score)
        existing.matched_terms = sorted(set(existing.matched_terms + candidate.matched_terms))
        if candidate.query not in existing.query.split(" | "):
            existing.query = f"{existing.query} | {candidate.query}"
        existing.teacher = merge_pipe_values(existing.teacher, candidate.teacher)
        existing.school = existing.school or candidate.school
        existing.contact = merge_pipe_values(existing.contact, candidate.contact)
        existing.research_direction = merge_pipe_values(
            existing.research_direction, candidate.research_direction
        )
        if len(candidate.details) > len(existing.details):
            existing.details = candidate.details
    return sorted(merged.values(), key=lambda item: (-item.score, item.platform, item.title))


def merge_state(state: dict[str, dict], candidates: list[Candidate]) -> list[dict]:
    current_time = now_iso()
    new_items: list[dict] = []

    for candidate in candidates:
        existing = state.get(candidate.url)
        if existing:
            existing["last_seen_at"] = current_time
            existing["seen_count"] += 1
            existing["score"] = max(existing["score"], candidate.score)
            existing["matched_terms"] = sorted(
                set(existing["matched_terms"] + candidate.matched_terms)
            )
            for source in candidate.source.split(","):
                if source not in existing["sources"]:
                    existing["sources"].append(source)
            for query in candidate.query.split(" | "):
                if query not in existing["queries"]:
                    existing["queries"].append(query)
            if len(candidate.title) > len(existing["title"]):
                existing["title"] = candidate.title
            if len(candidate.snippet) > len(existing["snippet"]):
                existing["snippet"] = candidate.snippet
            existing["teacher"] = merge_pipe_values(existing.get("teacher", ""), candidate.teacher)
            existing["school"] = existing.get("school", "") or candidate.school
            existing["contact"] = merge_pipe_values(existing.get("contact", ""), candidate.contact)
            existing["research_direction"] = merge_pipe_values(
                existing.get("research_direction", ""), candidate.research_direction
            )
            if len(candidate.details) > len(existing.get("details", "")):
                existing["details"] = candidate.details
            continue

        row = {
            "platform": candidate.platform,
            "title": candidate.title,
            "url": candidate.url,
            "snippet": candidate.snippet,
            "score": candidate.score,
            "matched_terms": candidate.matched_terms,
            "sources": candidate.source.split(","),
            "queries": candidate.query.split(" | "),
            "first_seen_at": current_time,
            "last_seen_at": current_time,
            "seen_count": 1,
            "teacher": candidate.teacher,
            "school": candidate.school,
            "contact": candidate.contact,
            "research_direction": candidate.research_direction,
            "details": candidate.details,
        }
        state[candidate.url] = row
        new_items.append(row)

    return sorted(new_items, key=lambda item: item["first_seen_at"], reverse=True)


def export_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "platform",
                "title",
                "url",
                "teacher",
                "school",
                "contact",
                "research_direction",
                "details",
                "score",
                "matched_terms",
                "sources",
                "queries",
                "first_seen_at",
                "last_seen_at",
                "seen_count",
                "snippet",
            ],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **row,
                    "matched_terms": ", ".join(row["matched_terms"]),
                    "sources": ", ".join(row["sources"]),
                    "queries": " | ".join(row["queries"]),
                }
            )


def export_html(path: Path, all_rows: list[dict], new_rows: list[dict]) -> None:
    def render_rows(rows: list[dict]) -> str:
        if not rows:
            return "<p>No items.</p>"
        cards = []
        for row in rows:
            cards.append(
                (
                    "<article class='card'>"
                    f"<div class='meta'>{html.escape(row['platform'])} | score {row['score']} | "
                    f"first seen {html.escape(row['first_seen_at'])}</div>"
                    f"<h3><a href='{html.escape(row['url'])}' target='_blank' rel='noreferrer'>"
                    f"{html.escape(row['title'])}</a></h3>"
                    f"<p>{html.escape(row['snippet'])}</p>"
                    f"<p><strong>老师</strong>: {html.escape(row.get('teacher', '') or '-')}</p>"
                    f"<p><strong>学校</strong>: {html.escape(row.get('school', '') or '-')}</p>"
                    f"<p><strong>联系方式</strong>: {html.escape(row.get('contact', '') or '-')}</p>"
                    f"<p><strong>研究方向</strong>: {html.escape(row.get('research_direction', '') or '-')}</p>"
                    f"<p><strong>其他说明</strong>: {html.escape(row.get('details', '') or '-')}</p>"
                    f"<div class='meta'>queries: {html.escape(' | '.join(row['queries']))}</div>"
                    "</article>"
                )
            )
        return "\n".join(cards)

    html_text = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>Admissions Monitor</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 32px auto; max-width: 960px; line-height: 1.6; }}
    h1, h2 {{ margin-bottom: 8px; }}
    .meta {{ color: #555; font-size: 14px; }}
    .card {{ border: 1px solid #ddd; border-radius: 12px; padding: 16px; margin: 16px 0; }}
    a {{ color: #0b57d0; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <h1>Admissions Monitor</h1>
  <p class="meta">Updated at {html.escape(now_iso())}. New items this run: {len(new_rows)}. Total stored items: {len(all_rows)}.</p>
  <h2>New This Run</h2>
  {render_rows(new_rows)}
  <h2>All Items</h2>
  {render_rows(all_rows)}
</body>
</html>"""
    path.write_text(html_text, encoding="utf-8")


def upload_to_google_sheets(rows: list[dict]) -> bool:
    sheet_id = os.getenv("GOOGLE_SHEET_ID", "").strip()
    service_account_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not sheet_id or not service_account_path:
        return False
    if Credentials is None or build is None:
        print("[google] google-api-python-client is not installed.")
        return False

    credentials = Credentials.from_service_account_file(
        service_account_path,
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    values = [[
        "platform",
        "title",
        "url",
        "teacher",
        "school",
        "contact",
        "research_direction",
        "details",
        "score",
        "matched_terms",
        "sources",
        "queries",
        "first_seen_at",
        "last_seen_at",
        "seen_count",
        "snippet",
    ]]
    for row in rows:
        values.append(
            [
                row["platform"],
                row["title"],
                row["url"],
                row.get("teacher", ""),
                row.get("school", ""),
                row.get("contact", ""),
                row.get("research_direction", ""),
                row.get("details", ""),
                row["score"],
                ", ".join(row["matched_terms"]),
                ", ".join(row["sources"]),
                " | ".join(row["queries"]),
                row["first_seen_at"],
                row["last_seen_at"],
                row["seen_count"],
                row["snippet"],
            ]
        )

    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range="Results!A1",
        valueInputOption="RAW",
        body={"values": values},
    ).execute()
    return True


def run_collection_pipeline() -> dict[str, object]:
    ensure_dirs()

    log("Collecting candidates...")
    candidates = collect_candidates()
    log(f"Collected {len(candidates)} unique candidates.")

    state = load_state()
    new_rows = merge_state(state, candidates)
    save_state(state)

    all_rows = sorted(
        state.values(),
        key=lambda row: (row["first_seen_at"], row["score"]),
        reverse=True,
    )

    export_csv(OUTPUT_DIR / "all_items.csv", all_rows)
    export_csv(OUTPUT_DIR / "new_items.csv", new_rows)
    export_html(OUTPUT_DIR / "report.html", all_rows, new_rows)

    uploaded = upload_to_google_sheets(all_rows)
    if uploaded:
        log("Uploaded results to Google Sheets.")
    else:
        log("Skipped Google Sheets upload.")

    log(f"New items this run: {len(new_rows)}")
    for row in new_rows[:20]:
        log(f"- [{row['platform']}] {row['title']}")
        log(f"  {row['url']}")

    log("")
    log(f"HTML report: {OUTPUT_DIR / 'report.html'}")
    log(f"All items CSV: {OUTPUT_DIR / 'all_items.csv'}")
    log(f"New items CSV: {OUTPUT_DIR / 'new_items.csv'}")

    return {
        "candidates": candidates,
        "new_rows": new_rows,
        "all_rows": all_rows,
        "uploaded_to_google_sheets": uploaded,
        "report_path": OUTPUT_DIR / "report.html",
        "all_items_path": OUTPUT_DIR / "all_items.csv",
        "new_items_path": OUTPUT_DIR / "new_items.csv",
    }


def main() -> int:
    run_collection_pipeline()
    return 0


if __name__ == "__main__":
    sys.exit(main())

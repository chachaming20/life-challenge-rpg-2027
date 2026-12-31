"""2027년 인생 챌린지 RPG — 독립형 웹앱(PWA) Flask + SQLite 백엔드.

- 자체 회원가입/로그인(닉네임 + 비밀번호)과 서명된 세션 쿠키를 사용한다.
  외부 플랫폼(피클 등)의 헤더·프록시 인증에 의존하지 않는다.
- 데이터는 모두 DATA_DIR/challenge.db (없으면 생성) 에만 저장한다.
  DATA_DIR 기본값은 이 파일 옆의 ./data 폴더.
- 로그인한 사용자만 /api/load 와 개인 데이터 API 를 호출할 수 있다(미로그인 401).
- "오늘"은 항상 한국 시간(Asia/Seoul, UTC+9) 날짜로 서버가 정한다.
"""
import base64
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

KST = timezone(timedelta(hours=9))

APP_VERSION = "2.0.0"

# ---------------------------------------------------------------------------
# 저장 위치 · 비밀 키 · 앱 설정
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def data_dir():
    d = (os.environ.get("DATA_DIR") or "").strip() or os.path.join(BASE_DIR, "data")
    os.makedirs(d, exist_ok=True)
    return d


def _load_or_create_secret():
    """SECRET_KEY 환경변수 → 없으면 DATA_DIR/.secret_key 를 자동 생성해 재시작에도 유지."""
    env = (os.environ.get("SECRET_KEY") or "").strip()
    if env:
        return env
    path = os.path.join(data_dir(), ".secret_key")
    for _ in range(3):
        try:
            with open(path, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if len(val) >= 32:
                return val
        except OSError:
            pass
        val = secrets.token_hex(32)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(val)
            return val
        except FileExistsError:
            continue
        except OSError:
            return val
    return secrets.token_hex(32)
CATALOG_VERSION = 3
WELCOME_COINS = 30
MAX_CUSTOM = 30
NICK_MAX = 16
TITLE_MAX = 30
DEFAULT_AVATAR = "🥚"

# Avatar look (free customization). Whitelists — anything else is rejected.
AVATAR_GENDERS = ("male", "female")          # v6.1: 남자 / 여자 캐릭터 (기본 female — 기존 외형 그대로)
AVATAR_SKINS = ("light", "warm", "tan", "deep")
AVATAR_HAIRS = ("short", "bob", "long", "wave")
AVATAR_HAIR_COLORS = ("black", "brown", "blonde", "pink", "sky")
AVATAR_DEFAULTS = {"gender": "female", "skin": "light", "hair": "short", "hair_color": "black"}
DEFAULT_OUTFIT = "tee"

# Proof photo (인증샷) limits. The page compresses to <= 80KB data URL; the
# server accepts a little headroom but never stores anything but a base64
# JPEG/PNG/WEBP data URL.
MAX_PHOTO_DATA_LEN = 100 * 1024      # characters of the data: URL string
MAX_PHOTO_BYTES = 80 * 1024          # decoded image bytes
PHOTO_DATA_RE = re.compile(r"^data:image/(jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.ensure_ascii = False
app.config.update(
    SECRET_KEY=_load_or_create_secret(),
    SESSION_COOKIE_NAME="challenge2027_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(os.environ.get("COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes")),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

# ---------------------------------------------------------------------------
# Static game data (catalog of 80 challenges, 69 shop items, 8 categories)
# ---------------------------------------------------------------------------

CATEGORIES = [
    {"id": "health", "name": "건강·수분", "emoji": "💧"},
    {"id": "fitness", "name": "운동·체력", "emoji": "🏃"},
    {"id": "study", "name": "학습·성장", "emoji": "📚"},
    {"id": "money", "name": "돈·절약", "emoji": "💰"},
    {"id": "home", "name": "정리·생활", "emoji": "🧹"},
    {"id": "mind", "name": "멘탈·휴식", "emoji": "🧘"},
    {"id": "hobby", "name": "취미·창작", "emoji": "🎨"},
    {"id": "social", "name": "관계·소통", "emoji": "🤝"},
]
CATEGORY_IDS = [c["id"] for c in CATEGORIES]
CATEGORY_BY_ID = {c["id"]: c for c in CATEGORIES}

DIFFICULTY = {
    "easy": {"label": "쉬움", "xp": 10, "coins": 10, "stars": 1, "photo_xp": 5, "photo_coins": 5},
    "normal": {"label": "보통", "xp": 20, "coins": 20, "stars": 2, "photo_xp": 10, "photo_coins": 10},
    "hard": {"label": "도전", "xp": 35, "coins": 35, "stars": 3, "photo_xp": 15, "photo_coins": 15},
}

# (id, category, title, difficulty, emoji)
_CHALLENGE_ROWS = [
    # 💧 건강·수분
    ("health01", "health", "물 2L 마시기", "normal", "💧"),
    ("health02", "health", "아침에 물 한 잔 마시기", "easy", "🥛"),
    ("health03", "health", "영양제 챙겨 먹기", "easy", "💊"),
    ("health04", "health", "아침 스트레칭 5분", "easy", "🤸"),
    ("health05", "health", "7시간 이상 푹 자기", "normal", "😴"),
    ("health06", "health", "20-20-20 눈 휴식하기", "easy", "👀"),
    ("health07", "health", "점심에 채소 한 접시", "normal", "🥗"),
    ("health08", "health", "단 음료·디저트 끊기", "hard", "🥤"),
    ("health09", "health", "저녁 8시 이후 안 먹기", "hard", "🌙"),
    ("health10", "health", "하루 세 끼 제때 먹기", "normal", "🍽️"),
    # 🏃 운동·체력
    ("fitness01", "fitness", "헬스장 가기", "hard", "🏋️"),
    ("fitness02", "fitness", "5,000보 걷기", "easy", "🚶"),
    ("fitness03", "fitness", "10,000보 걷기", "hard", "👟"),
    ("fitness04", "fitness", "계단으로 오르내리기", "easy", "🪜"),
    ("fitness05", "fitness", "러닝 3km", "hard", "🏃"),
    ("fitness06", "fitness", "플랭크 2분 버티기", "normal", "💪"),
    ("fitness07", "fitness", "스쿼트 30개", "normal", "🦵"),
    ("fitness08", "fitness", "점심 산책 10분", "easy", "🌤️"),
    ("fitness09", "fitness", "줄넘기 300개", "normal", "🪢"),
    ("fitness10", "fitness", "홈트레이닝 20분", "normal", "🏠"),
    # 📚 학습·성장
    ("study01", "study", "책 10쪽 읽기", "normal", "📖"),
    ("study02", "study", "영어 단어 5개 외우기", "easy", "🔤"),
    ("study03", "study", "뉴스 기사 1편 읽기", "easy", "📰"),
    ("study04", "study", "인강 1강 듣기", "normal", "🎧"),
    ("study05", "study", "업무 회고 3줄 쓰기", "normal", "📝"),
    ("study06", "study", "오늘 배운 것 1줄 메모", "easy", "🗒️"),
    ("study07", "study", "업계 트렌드 영상 1개 보기", "easy", "📺"),
    ("study08", "study", "자격증·스킬 공부 30분", "hard", "🎓"),
    ("study09", "study", "새 용어 3개 정리하기", "normal", "🧠"),
    ("study10", "study", "책 한 챕터 요약하기", "hard", "📚"),
    # 💰 돈·절약
    ("money01", "money", "무지출 데이", "hard", "🚫"),
    ("money02", "money", "커피값 아끼기", "easy", "☕"),
    ("money03", "money", "가계부 쓰기", "easy", "🧾"),
    ("money04", "money", "배달 음식 안 시키기", "normal", "🛵"),
    ("money05", "money", "잔돈 저축하기", "easy", "🐷"),
    ("money06", "money", "집밥 해 먹기", "normal", "🍳"),
    ("money07", "money", "구독 서비스 점검하기", "normal", "📱"),
    ("money08", "money", "충동구매 참기 (24시간)", "normal", "🛒"),
    ("money09", "money", "안 쓰는 물건 중고로 팔기", "hard", "🏷️"),
    ("money10", "money", "오늘 1만 원 이상 절약하기", "hard", "💰"),
    # 🧹 정리·생활
    ("home01", "home", "이불·침대 정리하기", "easy", "🛏️"),
    ("home02", "home", "책상 5분 정리하기", "easy", "🧹"),
    ("home03", "home", "빨래 개기", "normal", "👕"),
    ("home04", "home", "분리수거 하기", "normal", "♻️"),
    ("home05", "home", "설거지 바로 하기", "easy", "🧽"),
    ("home06", "home", "화분에 물 주기", "easy", "🪴"),
    ("home07", "home", "냉장고 정리하기", "normal", "🧊"),
    ("home08", "home", "쓰레기통 비우기", "normal", "🗑️"),
    ("home09", "home", "방 대청소 30분", "hard", "🧼"),
    ("home10", "home", "옷장 정리하기", "hard", "👔"),
    # 🧘 멘탈·휴식
    ("mind01", "mind", "명상 5분", "easy", "🧘"),
    ("mind02", "mind", "감사 일기 1줄", "easy", "🙏"),
    ("mind03", "mind", "산책 15분", "normal", "🌳"),
    ("mind04", "mind", "디지털 디톡스 1시간", "hard", "📵"),
    ("mind05", "mind", "12시 전에 눕기", "normal", "🛌"),
    ("mind06", "mind", "3분 호흡 고르기", "easy", "🌬️"),
    ("mind07", "mind", "핸드폰 없이 식사하기", "normal", "🍚"),
    ("mind08", "mind", "오늘 기분 기록하기", "easy", "😊"),
    ("mind09", "mind", "SNS 1시간 끊기", "normal", "🔕"),
    ("mind10", "mind", "1시간 온전한 휴식", "hard", "🛋️"),
    # 🎨 취미·창작
    ("hobby01", "hobby", "사진 1장 기록하기", "easy", "📸"),
    ("hobby02", "hobby", "글 3줄 쓰기", "easy", "✏️"),
    ("hobby03", "hobby", "드로잉 10분", "normal", "🖍️"),
    ("hobby04", "hobby", "악기 연습 10분", "normal", "🎸"),
    ("hobby05", "hobby", "숏폼 아이디어 1개 적기", "easy", "🎬"),
    ("hobby06", "hobby", "좋아하는 노래 1곡 감상", "easy", "🎵"),
    ("hobby07", "hobby", "영상 편집 연습 15분", "hard", "🎞️"),
    ("hobby08", "hobby", "새 레시피 도전하기", "hard", "🍜"),
    ("hobby09", "hobby", "서점·전시 구경 가기", "normal", "🖼️"),
    ("hobby10", "hobby", "일기 쓰기", "normal", "📔"),
    # 🤝 관계·소통
    ("social01", "social", "가족에게 안부 연락하기", "normal", "📞"),
    ("social02", "social", "친구에게 연락하기", "easy", "💬"),
    ("social03", "social", "고맙다고 말하기", "easy", "🙌"),
    ("social04", "social", "칭찬 한마디 하기", "easy", "👏"),
    ("social05", "social", "먼저 인사하기", "easy", "👋"),
    ("social06", "social", "함께 식사 약속 잡기", "hard", "🥂"),
    ("social07", "social", "오랜만에 안부 문자 보내기", "normal", "✉️"),
    ("social08", "social", "부모님께 전화드리기", "normal", "☎️"),
    ("social09", "social", "동료에게 고마운 점 전하기", "normal", "🤝"),
    ("social10", "social", "지인에게 이 앱 소개하기", "hard", "🎁"),
]

CHALLENGES = [
    {"id": cid, "cat": cat, "title": title, "diff": diff, "emoji": emoji}
    for cid, cat, title, diff, emoji in _CHALLENGE_ROWS
]
CHALLENGE_BY_ID = {c["id"]: c for c in CHALLENGES}

# Starter recommendations for a first-time user (5 small daily wins)
STARTER_IDS = ["health01", "health04", "fitness02", "study01", "mind02"]


def _item(item_id, kind, name, desc, price, **extra):
    d = {"id": item_id, "kind": kind, "name": name, "desc": desc, "price": price}
    d.update(extra)
    return d


ITEMS = [
    # 의상 (outfit) — '기본 티셔츠'는 무료 기본 착용(outfit=None → tee), 아래 7종은 상점 판매
    _item("outfit_hoodie", "outfit", "후드티", "편하게 입는 보라빛 후드티", 30, art="hoodie"),
    _item("outfit_track", "outfit", "트레이닝복", "가볍게 뛰기 좋은 민트 트레이닝복", 35, art="track"),
    _item("outfit_cardigan", "outfit", "가디건", "포근한 꿀빛 가디건", 45, art="cardigan"),
    _item("outfit_shirt", "outfit", "셔츠·정장", "단정한 네이비 정장과 빨간 넥타이", 80, art="shirt"),
    _item("outfit_explorer", "outfit", "탐험가 자켓", "주머니 가득한 카키 탐험가 자켓", 120, art="explorer"),
    _item("outfit_coat", "outfit", "겨울 코트", "따뜻한 겨울 코트", 150, art="coat"),
    _item("outfit_space", "outfit", "우주복", "별을 향해 떠나는 우주복", 280, art="space"),
    # 전설 오마주 의상 (legend, 350~600코인 — 원작명·공식 마크 없이 분위기만 살린 오리지널 도트)
    _item("outfit_check_haori", "outfit", "격자무늬 검객 겉옷", "초록·진남색 격자무늬 도트 겉옷과 어두운 이너", 480, art="check_haori", rarity="legend"),
    _item("outfit_ace_jersey", "outfit", "열혈 10번 농구 유니폼", "빨강·흰색 민소매 유니폼에 등번호 10", 420, art="ace_jersey", rarity="legend"),
    _item("outfit_flame_cape", "outfit", "노을빛 번개 망토", "노랑·주황 그라데이션의 번개 무늬 망토", 460, art="flame_cape", rarity="legend"),
    _item("outfit_orange_gi", "outfit", "전설의 무술가 도복", "주황 상의에 파란 띠를 두른 무술가 도복", 520, art="orange_gi", rarity="legend"),
    _item("outfit_dark_coat", "outfit", "밤하늘 마법 로브", "별빛 금테가 흐르는 짙은 남색 롱코트", 550, art="dark_coat", rarity="legend"),
    # 모자 (hat)
    _item("hat_cap", "hat", "볼캡", "어디에나 어울리는 파란 볼캡", 25, art="cap"),
    _item("hat_beanie", "hat", "비니", "포근한 빨간 비니와 흰 폼폼", 30, art="beanie"),
    _item("hat_bucket", "hat", "버킷햇", "햇살 가린 카키 버킷햇", 45, art="bucket"),
    _item("hat_headphones", "hat", "헤드폰", "리듬을 타는 파란 헤드폰", 70, art="headphones"),
    _item("hat_wizard", "hat", "마법사 모자", "별이 반짝이는 보라 마법사 모자", 150, art="wizard"),
    _item("hat_crown", "hat", "황금 왕관", "보석이 박힌 전설의 왕관", 220, art="crown"),
    # 전설 오마주 모자 (legend)
    _item("hat_straw_hat", "hat", "대항해 밀짚모자", "빨간 리본을 두른 챙 넓은 노란 밀짚모자", 380, art="straw_hat", rarity="legend"),
    _item("hat_shinobi_band", "hat", "바람의 닌자 머리띠", "은빛 금속판을 단 진파랑 닌자 머리띠", 360, art="shinobi_band", rarity="legend"),
    _item("hat_hero_visor", "hat", "전설의 붉은 머리끈", "뒤로 펄럭이는 붉은 투지의 머리끈", 350, art="hero_visor", rarity="legend"),
    # 악세사리 (accessory)
    _item("acc_heart", "accessory", "볼하트 스티커", "볼에 콕 붙인 사랑스러운 하트", 20, art="heart"),
    _item("acc_star", "accessory", "별 스티커", "볼에 반짝이는 별 스티커", 20, art="star"),
    _item("acc_glasses", "accessory", "동그란 안경", "공부가 잘 될 것 같은 동그란 안경", 25, art="glasses"),
    _item("acc_sunglasses", "accessory", "선글라스", "쿨하게 쓰는 짙은 선글라스", 35, art="sunglasses"),
    _item("acc_scarf", "accessory", "목도리", "겨울에도 따뜻한 빨간 목도리", 40, art="scarf"),
    _item("acc_backpack", "accessory", "백팩", "어디든 함께하는 든든한 백팩", 60, art="backpack"),
    # 전설 오마주 악세사리 (legend)
    _item("acc_wood_sword", "accessory", "연습용 목검", "등 뒤에 메는 귀여운 도트 목검", 400, art="wood_sword", rarity="legend"),
    _item("acc_crimson_scarf", "accessory", "전사의 붉은 목도리", "길게 펄럭이는 롱 빨간 스카프", 370, art="crimson_scarf", rarity="legend"),
    _item("acc_gold_earrings", "accessory", "황금 달빛 귀걸이", "귀에 반짝이는 심플한 황금 초승달 귀걸이", 450, art="gold_earrings", rarity="legend"),
    _item("acc_pixel_basketball", "accessory", "불꽃 미니 농구공", "옆에 통통 떠 있는 도트 농구공", 390, art="pixel_basketball", rarity="legend"),
    # 펫 (pet)
    _item("pet_chick", "pet", "병아리", "삐약삐약 노란 병아리", 40, art="chick"),
    _item("pet_cat", "pet", "고양이", "도도한 회색 고양이", 55, art="cat"),
    _item("pet_dog", "pet", "강아지", "꼬리 흔드는 갈색 강아지", 70, art="dog"),
    _item("pet_rabbit", "pet", "토끼", "깡총깡총 하얀 토끼", 80, art="rabbit"),
    _item("pet_penguin", "pet", "펭귄", "뒤뚱뒤뚱 아기 펭귄", 95, art="penguin"),
    _item("pet_bear", "pet", "곰인형", "포근한 갈색 곰인형", 120, art="bear"),
    _item("pet_fox", "pet", "여우", "영리한 주황 여우", 170, art="fox"),
    _item("pet_dragon", "pet", "아기 드래곤", "전설의 아기 드래곤", 320, art="dragon"),
    # 칭호 (title)
    _item("title_first", "title", "첫 걸음 탐험가", "2027 첫 챌린지를 담은 용기", 20, text="첫 걸음 탐험가"),
    _item("title_water", "title", "수분 마스터", "물 2L를 거뜬히 마시는 촉촉한 하루", 40, text="수분 마스터"),
    _item("title_morning", "title", "아침형 인간", "해가 뜨기 전에 하루를 여는 사람", 60, text="아침형 인간"),
    _item("title_saver", "title", "절약의 신", "커피값도 아끼는 알뜰왕", 80, text="절약의 신"),
    _item("title_gym", "title", "헬창 꿈나무", "헬스장 문을 여는 순간 성장 시작", 100, text="헬창 꿈나무"),
    _item("title_escape", "title", "작심삼일 탈출러", "3일을 넘겨 진짜 습관을 만든 사람", 120, text="작심삼일 탈출러"),
    _item("title_reader", "title", "지식 수집가", "책과 강의로 하루를 채우는 사람", 140, text="지식 수집가"),
    _item("title_calm", "title", "마음의 평화", "명상으로 하루를 정돈하는 사람", 160, text="마음의 평화"),
    _item("title_social", "title", "인싸의 씨앗", "먼저 인사하는 다정한 사람", 180, text="인싸의 씨앗"),
    _item("title_legend", "title", "2027 전설", "올 한 해를 장악한 최고의 모험가", 300, text="2027 전설"),
    # 테두리 (frame)
    _item("frame_sprout", "frame", "새싹 테두리", "연두빛 싱그러운 기본 테두리", 30, c1="#86EFAC", c2="#22C55E", style="ring"),
    _item("frame_sky", "frame", "하늘 테두리", "맑은 하늘빛 테두리", 50, c1="#7DD3FC", c2="#3B82F6", style="ring"),
    _item("frame_peach", "frame", "복숭아 테두리", "새해 아침 같은 복숭아빛", 50, c1="#FDBA74", c2="#FB7185", style="ring"),
    _item("frame_violet", "frame", "보랏빛 테두리", "신비로운 보라빛 테두리", 70, c1="#C4B5FD", c2="#8B5CF6", style="ring"),
    _item("frame_ocean", "frame", "바다 테두리", "깊은 바다빛 테두리", 90, c1="#22D3EE", c2="#1D4ED8", style="ring"),
    _item("frame_gold", "frame", "골드 테두리", "반짝이는 금빛 테두리와 후광", 120, c1="#FDE047", c2="#F59E0B", style="glow"),
    _item("frame_star", "frame", "별빛 테두리", "은하수처럼 빛나는 별빛", 150, c1="#A5B4FC", c2="#6366F1", style="glow"),
    _item("frame_rainbow", "frame", "무지개 테두리", "일곱 빛깔이 흐르는 무지개", 180, c1="#F472B6", c2="#38BDF8", style="rainbow"),
    _item("frame_flame", "frame", "불꽃 테두리", "뜨거운 열정의 불꽃", 200, c1="#FB923C", c2="#EF4444", style="glow"),
    _item("frame_crown", "frame", "왕관 테두리", "전설의 왕관이 얹어진 금빛", 350, c1="#FACC15", c2="#B45309", style="royal"),
    # 배지 (badge) — 1.0.0 하위 호환용 슬롯. 신규 상점 진열에서는 숨김(legacy).
    _item("badge_sprout", "badge", "새싹", "갓 깨어난 새싹 친구", 20, emoji="🌱", legacy=True),
    _item("badge_drop", "badge", "물방울", "촉촉한 물방울 친구", 30, emoji="💧", legacy=True),
    _item("badge_cat", "badge", "고양이", "도도한 고양이 친구", 40, emoji="🐱", legacy=True),
    _item("badge_fire", "badge", "불꽃", "꺼지지 않는 의지의 불꽃", 50, emoji="🔥", legacy=True),
    _item("badge_fox", "badge", "여우", "영리한 여우 친구", 60, emoji="🦊", legacy=True),
    _item("badge_bear", "badge", "곰돌이", "포근한 곰돌이 친구", 60, emoji="🐻", legacy=True),
    _item("badge_unicorn", "badge", "유니콘", "반짝이는 유니콘", 120, emoji="🦄", legacy=True),
    _item("badge_wizard", "badge", "마법사", "2027을 마법처럼 만드는", 140, emoji="🧙", legacy=True),
    _item("badge_dragon", "badge", "드래곤", "전설의 드래곤 친구", 220, emoji="🐉", legacy=True),
    _item("badge_crown", "badge", "왕관", "랭킹 1위의 품격", 280, emoji="👑", legacy=True),
]
ITEM_BY_ID = {it["id"]: it for it in ITEMS}
SLOTS = ("title", "frame", "badge", "outfit", "hat", "accessory", "pet")
EQUIP_SLOTS = SLOTS

# Party (invite) bonus: when a new member finishes their first nickname setup,
# the room owner gets +50 coins (once per member, up to 20 members = 1,000) and
# the joining member starts with 30 + 20 = 50 coins.
PARTY_INVITE_BONUS = 50
PARTY_WELCOME_BONUS = 20
PARTY_INVITE_MAX = 20

# ---------------------------------------------------------------------------
# 1.2.0 — Long-term goals (중장기 목표) & party co-op goals (파티 공동 목표)
# ---------------------------------------------------------------------------
LONG_GOAL_TYPES = ("accumulate", "weight", "streak")
LONG_GOAL_MAX = 20
GOAL_TITLE_MAX = 30
GOAL_UNIT_MAX = 6
GOAL_EMOJI_MAX = 8
GOAL_REWARD_ACCUMULATE = {"xp": 100, "coins": 100}
GOAL_REWARD_WEIGHT = {"xp": 120, "coins": 120}
GOAL_REWARD_STREAK_DAILY = {"xp": 15, "coins": 15}
STREAK_MILESTONES = (7, 30, 100)
STREAK_TARGET_MAX = 3650
PARTY_GOAL_MAX = 30
PARTY_LOG_REWARD = {"xp": 10, "coins": 10}
PARTY_LOG_DAILY_REWARD_CAP = 10
PARTY_LOG_DAILY_MAX = 20
PARTY_LOG_MAX_AMOUNT = 1000.0
PARTY_CLEAR_REWARD = {"xp": 100, "coins": 100}

# Recommended one-tap templates (generic examples only — no personal details).
LONG_GOAL_TEMPLATES = [
    {"id": "tpl_no_alcohol", "type": "streak", "title": "금주 30일 도전", "emoji": "🍺", "unit": "일", "target_value": 30},
    {"id": "tpl_no_smoking", "type": "streak", "title": "금연 100일 도전", "emoji": "🚭", "unit": "일", "target_value": 100},
    {"id": "tpl_run100", "type": "accumulate", "title": "러닝 100km 채우기", "emoji": "🏃", "unit": "km", "target_value": 100},
    {"id": "tpl_diet5", "type": "weight", "title": "다이어트 -5kg 감량", "emoji": "⚖️", "unit": "kg", "target_value": 0, "needs_input": True},
    {"id": "tpl_books12", "type": "accumulate", "title": "책 12권 읽기", "emoji": "📚", "unit": "권", "target_value": 12},
    {"id": "tpl_save300", "type": "accumulate", "title": "저축 300만 원", "emoji": "💰", "unit": "원", "target_value": 3000000},
]

PARTY_GOAL_TEMPLATES = [
    {"id": "ptpl_run100", "title": "다 같이 러닝 100km", "emoji": "🏃", "unit": "km", "target_value": 100},
    {"id": "ptpl_books10", "title": "파티 책 10권 읽기", "emoji": "📚", "unit": "권", "target_value": 10},
    {"id": "ptpl_nodrink30", "title": "함께 금주 누적 30일", "emoji": "🚫", "unit": "일", "target_value": 30},
    {"id": "ptpl_workout50", "title": "다 같이 운동 50회", "emoji": "💪", "unit": "회", "target_value": 50},
]

# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  user_id TEXT PRIMARY KEY,
  nickname TEXT,
  xp INTEGER NOT NULL DEFAULT 0,
  coins INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  avatar_skin TEXT NOT NULL DEFAULT 'light',
  avatar_hair TEXT NOT NULL DEFAULT 'short',
  avatar_hair_color TEXT NOT NULL DEFAULT 'black',
  avatar_gender TEXT NOT NULL DEFAULT 'female',
  role TEXT NOT NULL DEFAULT 'owner',
  login_id TEXT,
  password_hash TEXT,
  invite_code TEXT,
  invited_by TEXT
);
CREATE TABLE IF NOT EXISTS selected (
  user_id TEXT NOT NULL,
  challenge_id TEXT NOT NULL,
  added_at TEXT,
  PRIMARY KEY (user_id, challenge_id)
);
CREATE TABLE IF NOT EXISTS custom_challenges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  title TEXT NOT NULL,
  category TEXT NOT NULL,
  difficulty TEXT NOT NULL,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS checks (
  user_id TEXT NOT NULL,
  day TEXT NOT NULL,
  challenge_id TEXT NOT NULL,
  xp INTEGER NOT NULL,
  coins INTEGER NOT NULL,
  created_at TEXT,
  PRIMARY KEY (user_id, day, challenge_id)
);
CREATE TABLE IF NOT EXISTS check_photos (
  user_id TEXT NOT NULL,
  day TEXT NOT NULL,
  challenge_id TEXT NOT NULL,
  photo_data TEXT NOT NULL,
  bonus_xp INTEGER NOT NULL DEFAULT 0,
  bonus_coins INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  PRIMARY KEY (user_id, day, challenge_id)
);
CREATE TABLE IF NOT EXISTS items_owned (
  user_id TEXT NOT NULL,
  item_id TEXT NOT NULL,
  bought_at TEXT,
  PRIMARY KEY (user_id, item_id)
);
CREATE TABLE IF NOT EXISTS equipped (
  user_id TEXT NOT NULL,
  slot TEXT NOT NULL,
  item_id TEXT NOT NULL,
  PRIMARY KEY (user_id, slot)
);
CREATE TABLE IF NOT EXISTS party_bonuses (
  member_id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  bonus_coins INTEGER NOT NULL,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS long_goals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  type TEXT NOT NULL,
  title TEXT NOT NULL,
  emoji TEXT NOT NULL DEFAULT '🎯',
  unit TEXT NOT NULL DEFAULT '',
  target_value REAL NOT NULL DEFAULT 0,
  current_value REAL NOT NULL DEFAULT 0,
  start_value REAL NOT NULL DEFAULT 0,
  start_date TEXT,
  best_days INTEGER NOT NULL DEFAULT 0,
  completed_at TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS long_goal_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  goal_id INTEGER NOT NULL,
  user_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'add',
  day TEXT NOT NULL,
  amount REAL NOT NULL DEFAULT 0,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS party_goals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_by TEXT NOT NULL,
  title TEXT NOT NULL,
  emoji TEXT NOT NULL DEFAULT '🤝',
  unit TEXT NOT NULL DEFAULT '',
  target_value REAL NOT NULL DEFAULT 0,
  current_value REAL NOT NULL DEFAULT 0,
  deadline TEXT,
  completed_at TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS party_goal_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  goal_id INTEGER NOT NULL,
  user_id TEXT NOT NULL,
  day TEXT NOT NULL,
  amount REAL NOT NULL DEFAULT 0,
  rewarded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS party_goal_rewards (
  goal_id INTEGER NOT NULL,
  user_id TEXT NOT NULL,
  bonus_xp INTEGER NOT NULL DEFAULT 0,
  bonus_coins INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  PRIMARY KEY (goal_id, user_id)
);
"""

# Columns added after 1.0.0. Older databases get them with ALTER TABLE on
# every connect (safe to run repeatedly).
MIGRATE_COLUMNS = (
    ("users", "avatar_skin", "TEXT NOT NULL DEFAULT 'light'"),
    ("users", "avatar_hair", "TEXT NOT NULL DEFAULT 'short'"),
    ("users", "avatar_hair_color", "TEXT NOT NULL DEFAULT 'black'"),
    ("users", "avatar_gender", "TEXT NOT NULL DEFAULT 'female'"),
    ("users", "role", "TEXT NOT NULL DEFAULT 'owner'"),
    ("users", "login_id", "TEXT"),
    ("users", "password_hash", "TEXT"),
    ("users", "invite_code", "TEXT"),
    ("users", "invited_by", "TEXT"),
    ("checks", "has_photo", "INTEGER NOT NULL DEFAULT 0"),
)

# Unique indexes for the standalone login + invite codes (NULLs are distinct in SQLite).
MIGRATE_INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_login ON users(login_id COLLATE NOCASE);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_invite ON users(invite_code);
"""

def kst_today():
    """Today's date in Asia/Seoul as YYYY-MM-DD."""
    return datetime.now(KST).strftime("%Y-%m-%d")


def now_iso():
    return datetime.now(KST).isoformat(timespec="seconds")


def db_path():
    return os.path.join(data_dir(), "challenge.db")


def migrate(con):
    """Bring a 1.0.0 database up to date: add missing columns via ALTER TABLE."""
    cache = {}
    for table, col, ddl in MIGRATE_COLUMNS:
        if table not in cache:
            cache[table] = {r["name"] for r in con.execute("PRAGMA table_info(%s)" % table).fetchall()}
        if col in cache[table]:
            continue
        try:
            con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl))
        except sqlite3.OperationalError:
            # A concurrent request may have added it first.
            names = {r["name"] for r in con.execute("PRAGMA table_info(%s)" % table).fetchall()}
            if col not in names:
                raise
        cache[table].add(col)


def connect():
    con = sqlite3.connect(db_path(), timeout=8, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 8000")
    con.executescript(SCHEMA)
    migrate(con)
    try:
        con.executescript(MIGRATE_INDEXES)
    except sqlite3.IntegrityError:
        # An older DB with duplicate legacy values: login/invite uniqueness is still
        # enforced by the auth code itself, so the app keeps working.
        pass
    return con


@contextmanager
def immediate(con):
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


class ApiError(Exception):
    def __init__(self, code, message, status=400, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra


def err(code, message, status=400, **extra):
    payload = {"ok": False, "code": code, "message": message}
    payload.update(extra)
    return jsonify(payload), status


def req_user():
    """Logged-in user id taken from the signed HttpOnly session cookie."""
    uid = session.get("uid")
    if not isinstance(uid, str) or not uid or len(uid) > 128:
        return None
    return uid


def body_json():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def req_role():
    """Standalone build: every signed-in user owns their own account."""
    return "owner"


# ---------------------------------------------------------------------------
# 자체 로그인(회원가입/로그인/로그아웃) · 파티 초대 코드
# ---------------------------------------------------------------------------
PASSWORD_MIN = 4
PASSWORD_MAX = 128
USERNAME_MIN = 2
INVITE_LEN = 6
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 헷갈리는 0/O/1/I 제외
PASSWORD_HASH_METHOD = "pbkdf2:sha256"

# 로그인 실패 횟수 제한(메모리 내, 서버 재시작 시 초기화)
LOGIN_WINDOW_SEC = 600
LOGIN_MAX_FAILS = 8
_login_fails = {}
_login_lock = threading.Lock()


def normalize_login(value):
    """로그인 아이디 정규화: 공백 정리 + 소문자."""
    return " ".join(str(value or "").split()).lower()


def normalize_invite_code(value):
    """초대 코드 정규화: 공백·하이픈 제거 + 대문자."""
    return re.sub(r"[\s\-]", "", str(value or "")).upper()


def new_user_id():
    return "u_" + secrets.token_hex(8)


def new_invite_code(con):
    for _ in range(20):
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LEN))
        if con.execute("SELECT 1 FROM users WHERE invite_code = ?", (code,)).fetchone() is None:
            return code
    return "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LEN))


def _client_key():
    fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    ip = fwd or (request.remote_addr or "")
    return ip


def login_blocked(key):
    now = time.time()
    with _login_lock:
        item = _login_fails.get(key)
        if not item:
            return False
        count, first = item
        if now - first > LOGIN_WINDOW_SEC:
            _login_fails.pop(key, None)
            return False
        return count >= LOGIN_MAX_FAILS


def login_record_fail(key):
    now = time.time()
    with _login_lock:
        count, first = _login_fails.get(key, (0, now))
        if now - first > LOGIN_WINDOW_SEC:
            count, first = 0, now
        _login_fails[key] = (count + 1, first)
        if len(_login_fails) > 5000:
            for k, (c, f) in list(_login_fails.items()):
                if now - f > LOGIN_WINDOW_SEC:
                    _login_fails.pop(k, None)


def login_clear(key):
    with _login_lock:
        _login_fails.pop(key, None)


def start_session(uid):
    session.clear()
    session["uid"] = uid
    session.permanent = True


# 로그인 없이 부를 수 있는 API (인증 자체를 다루는 라우트만)
PUBLIC_API_PATHS = {
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
}


@app.before_request
def guard_api_auth():
    """모든 개인 데이터 API 는 로그인한 사용자만 호출 가능(아니면 401 JSON)."""
    path = request.path
    if not path.startswith("/api/"):
        return None
    if path in PUBLIC_API_PATHS:
        return None
    if not req_user():
        return err("auth_required", "로그인이 필요해요. 로그인 후 이용해 주세요.", 401)
    return None


@app.after_request
def add_safety_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp

def clean_avatar(skin, hair, hair_color, gender=None):
    return {
        "gender": gender if gender in AVATAR_GENDERS else AVATAR_DEFAULTS["gender"],
        "skin": skin if skin in AVATAR_SKINS else AVATAR_DEFAULTS["skin"],
        "hair": hair if hair in AVATAR_HAIRS else AVATAR_DEFAULTS["hair"],
        "hair_color": hair_color if hair_color in AVATAR_HAIR_COLORS else AVATAR_DEFAULTS["hair_color"],
    }


def empty_equipped():
    return {slot: None for slot in SLOTS}


# ---------------------------------------------------------------------------
# Game rules
# ---------------------------------------------------------------------------

def level_from_xp(xp):
    """Level from total XP. XP to reach Lv.N is 25*(N-1)*N (Lv.2=50, Lv.3=150 ...)."""
    xp = max(0, int(xp))
    lvl = 1
    while 25 * lvl * (lvl + 1) <= xp:
        lvl += 1
    return lvl


def level_bounds(lvl):
    floor = 25 * (lvl - 1) * lvl
    ceil = 25 * lvl * (lvl + 1)
    return floor, ceil


def calc_streaks(date_strs, today):
    """Return (current_streak, longest_streak).

    Current streak counts back from today (or yesterday if today has no check
    yet, so a streak is not lost while the day is still going).
    """
    dates = set(date_strs)
    d = date.fromisoformat(today)
    cur = 0
    cursor = d if today in dates else d - timedelta(days=1)
    while cursor.isoformat() in dates:
        cur += 1
        cursor -= timedelta(days=1)
    longest = 0
    run = 0
    prev = None
    for ds in sorted(dates):
        dd = date.fromisoformat(ds)
        if prev is not None and (dd - prev).days == 1:
            run += 1
        else:
            run = 1
        if run > longest:
            longest = run
        prev = dd
    if cur > longest:
        longest = cur
    return cur, longest


def apply_delta(con, uid, dxp, dcoins):
    con.execute(
        "UPDATE users SET xp = MAX(0, xp + ?), coins = MAX(0, coins + ?) WHERE user_id = ?",
        (dxp, dcoins, uid),
    )


def resolve_challenge(con, uid, cid):
    """A base catalog challenge or one of this user's own custom challenges."""
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return None
    if cid in CHALLENGE_BY_ID:
        c = CHALLENGE_BY_ID[cid]
        return {"id": cid, "title": c["title"], "category": c["cat"], "difficulty": c["diff"], "custom": False}
    if cid.startswith("custom:"):
        try:
            rid = int(cid.split(":", 1)[1])
        except (ValueError, IndexError):
            return None
        row = con.execute(
            "SELECT id, title, category, difficulty FROM custom_challenges WHERE id = ? AND user_id = ?",
            (rid, uid),
        ).fetchone()
        if row is not None:
            return {
                "id": "custom:%d" % row["id"],
                "title": row["title"],
                "category": row["category"],
                "difficulty": row["difficulty"],
                "custom": True,
            }
    return None


# ---------------------------------------------------------------------------
# Payload builders
# ---------------------------------------------------------------------------

def default_me(uid, today, role="owner"):
    floor, ceil = level_bounds(1)
    return {
        "user_id": uid,
        "is_new": True,
        "has_profile": False,
        "nickname": "",
        "xp": 0,
        "coins": 0,
        "level": 1,
        "level_floor": floor,
        "level_ceil": ceil,
        "equipped": empty_equipped(),
        "avatar": dict(AVATAR_DEFAULTS),
        "role": role,
        "selected": [],
        "custom": [],
        "checked_today": [],
        "photo_today": [],
        "today_photo_done": 0,
        "photo_count": 0,
        "party_bonus_count": 0,
        "party_bonus_coins": 0,
        "owned": [],
        "today": today,
        "today_done": 0,
        "today_total": 0,
        "streak_current": 0,
        "streak_longest": 0,
        "total_done": 0,
        "active_days": 0,
        "long_goals": [],
        "invite_code": "",
        "invited_by": None,
        "invited_by_nickname": None,
    }


def _equipped_map(con, uid=None):
    out = {}
    if uid is None:
        rows = con.execute("SELECT user_id, slot, item_id FROM equipped").fetchall()
    else:
        rows = con.execute("SELECT user_id, slot, item_id FROM equipped WHERE user_id = ?", (uid,)).fetchall()
    for r in rows:
        if r["slot"] in SLOTS and r["item_id"] in ITEM_BY_ID:
            if r["user_id"] not in out:
                out[r["user_id"]] = empty_equipped()
            out[r["user_id"]][r["slot"]] = r["item_id"]
    return out


def _party_totals(con, uid):
    row = con.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(bonus_coins), 0) AS c FROM party_bonuses WHERE owner_id = ?",
        (uid,),
    ).fetchone()
    return int(row["n"]), int(row["c"])


def me_payload(con, uid, today):
    row = con.execute(
        "SELECT user_id, nickname, xp, coins, avatar_skin, avatar_hair, avatar_hair_color, avatar_gender, role, "
        "invite_code, invited_by FROM users WHERE user_id = ?",
        (uid,),
    ).fetchone()
    if row is None:
        return default_me(uid, today, req_role())

    invited_by = row["invited_by"] if "invited_by" in row.keys() else None
    invited_by_nickname = None
    if invited_by:
        owner_row = con.execute("SELECT nickname FROM users WHERE user_id = ?", (invited_by,)).fetchone()
        if owner_row is not None and owner_row["nickname"]:
            invited_by_nickname = owner_row["nickname"]

    xp = max(0, row["xp"])
    coins = max(0, row["coins"])
    nick = row["nickname"] or ""
    lvl = level_from_xp(xp)
    floor, ceil = level_bounds(lvl)
    avatar = clean_avatar(row["avatar_skin"], row["avatar_hair"], row["avatar_hair_color"], row["avatar_gender"])
    role = row["role"] if row["role"] in ("owner", "member") else req_role()

    custom_rows = con.execute(
        "SELECT id, title, category, difficulty FROM custom_challenges WHERE user_id = ? ORDER BY id",
        (uid,),
    ).fetchall()
    custom = [
        {"id": "custom:%d" % r["id"], "title": r["title"], "category": r["category"], "difficulty": r["difficulty"]}
        for r in custom_rows
    ]
    custom_ids = {c["id"] for c in custom}

    sel_rows = con.execute(
        "SELECT challenge_id FROM selected WHERE user_id = ? ORDER BY rowid", (uid,)
    ).fetchall()
    selected = [r["challenge_id"] for r in sel_rows if r["challenge_id"] in CHALLENGE_BY_ID or r["challenge_id"] in custom_ids]
    sel_set = set(selected)

    chk_rows = con.execute(
        "SELECT challenge_id FROM checks WHERE user_id = ? AND day = ? ORDER BY rowid", (uid, today)
    ).fetchall()
    checked_today = [r["challenge_id"] for r in chk_rows if r["challenge_id"] in sel_set]

    photo_rows = con.execute(
        "SELECT challenge_id FROM check_photos WHERE user_id = ? AND day = ? ORDER BY rowid", (uid, today)
    ).fetchall()
    photo_today = [r["challenge_id"] for r in photo_rows if r["challenge_id"] in sel_set]
    photo_count = con.execute(
        "SELECT COUNT(*) AS n FROM check_photos WHERE user_id = ?", (uid,)
    ).fetchone()["n"]

    owned_rows = con.execute(
        "SELECT item_id FROM items_owned WHERE user_id = ? ORDER BY bought_at, item_id", (uid,)
    ).fetchall()
    owned = [r["item_id"] for r in owned_rows if r["item_id"] in ITEM_BY_ID]

    equipped = _equipped_map(con, uid).get(uid, empty_equipped())
    party_count, party_coins = _party_totals(con, uid)

    date_rows = con.execute("SELECT DISTINCT day FROM checks WHERE user_id = ?", (uid,)).fetchall()
    date_list = [r["day"] for r in date_rows]
    cur, longest = calc_streaks(date_list, today)
    total_done = con.execute("SELECT COUNT(*) AS n FROM checks WHERE user_id = ?", (uid,)).fetchone()["n"]

    return {
        "user_id": uid,
        "is_new": False,
        "has_profile": bool(nick),
        "nickname": nick,
        "xp": xp,
        "coins": coins,
        "level": lvl,
        "level_floor": floor,
        "level_ceil": ceil,
        "equipped": equipped,
        "avatar": avatar,
        "role": role,
        "selected": selected,
        "custom": custom,
        "checked_today": checked_today,
        "photo_today": photo_today,
        "today_photo_done": len(photo_today),
        "photo_count": int(photo_count),
        "party_bonus_count": party_count,
        "party_bonus_coins": party_coins,
        "owned": owned,
        "today": today,
        "today_done": len(checked_today),
        "today_total": len(selected),
        "streak_current": cur,
        "streak_longest": longest,
        "total_done": total_done,
        "active_days": len(date_list),
        "long_goals": long_goals_payload(con, uid, today),
        "invite_code": (row["invite_code"] or "") if "invite_code" in row.keys() else "",
        "invited_by": invited_by,
        "invited_by_nickname": invited_by_nickname,
    }


def leaderboard_payload(con, today):
    users = con.execute(
        "SELECT user_id, nickname, xp, avatar_skin, avatar_hair, avatar_hair_color, avatar_gender "
        "FROM users WHERE nickname IS NOT NULL AND nickname <> ''"
    ).fetchall()
    if not users:
        return []

    equipped_all = _equipped_map(con)
    today_counts = {
        r["user_id"]: r["n"]
        for r in con.execute("SELECT user_id, COUNT(*) AS n FROM checks WHERE day = ? GROUP BY user_id", (today,)).fetchall()
    }
    photo_today_counts = {
        r["user_id"]: r["n"]
        for r in con.execute("SELECT user_id, COUNT(*) AS n FROM check_photos WHERE day = ? GROUP BY user_id", (today,)).fetchall()
    }
    photo_total_counts = {
        r["user_id"]: r["n"]
        for r in con.execute("SELECT user_id, COUNT(*) AS n FROM check_photos GROUP BY user_id").fetchall()
    }
    dates_by_user = {}
    for r in con.execute("SELECT DISTINCT user_id, day FROM checks").fetchall():
        dates_by_user.setdefault(r["user_id"], []).append(r["day"])

    out = []
    for u in users:
        uid = u["user_id"]
        xp = max(0, u["xp"])
        lvl = level_from_xp(xp)
        cur, longest = calc_streaks(dates_by_user.get(uid, []), today)
        out.append({
            "user_id": uid,
            "nickname": u["nickname"],
            "level": lvl,
            "total_xp": xp,
            "today_done": today_counts.get(uid, 0),
            "today_photo_done": int(photo_today_counts.get(uid, 0)),
            "total_photos": int(photo_total_counts.get(uid, 0)),
            "streak_current": cur,
            "streak_longest": longest,
            "equipped": equipped_all.get(uid, empty_equipped()),
            "avatar": clean_avatar(u["avatar_skin"], u["avatar_hair"], u["avatar_hair_color"], u["avatar_gender"]),
        })
    out.sort(key=lambda e: (-e["total_xp"], -e["level"], e["user_id"]))
    return out


def take_today_check(con, uid, today, cid):
    """Remove today's check and its proof photo. Returns (dxp, dcoins, had_check, had_photo)."""
    chk = con.execute(
        "SELECT xp, coins FROM checks WHERE user_id = ? AND day = ? AND challenge_id = ?",
        (uid, today, cid),
    ).fetchone()
    ph = con.execute(
        "SELECT bonus_xp, bonus_coins FROM check_photos WHERE user_id = ? AND day = ? AND challenge_id = ?",
        (uid, today, cid),
    ).fetchone()
    if chk is None and ph is None:
        return 0, 0, False, False
    con.execute("DELETE FROM checks WHERE user_id = ? AND day = ? AND challenge_id = ?", (uid, today, cid))
    con.execute("DELETE FROM check_photos WHERE user_id = ? AND day = ? AND challenge_id = ?", (uid, today, cid))
    dxp = int(chk["xp"] if chk is not None else 0) + int(ph["bonus_xp"] if ph is not None else 0)
    dcoins = int(chk["coins"] if chk is not None else 0) + int(ph["bonus_coins"] if ph is not None else 0)
    return dxp, dcoins, chk is not None, ph is not None


def photo_magic_ok(mime, raw):
    """Make sure the base64 payload really is the image type its data URL claims."""
    if mime in ("jpeg", "jpg"):
        return raw.startswith(b"\xff\xd8\xff")
    if mime == "png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def validate_photo_data(photo):
    """Return (ok, error_message). Accepts only small base64 JPEG/PNG/WEBP data URLs."""
    if not isinstance(photo, str) or not photo:
        return False, "사진 데이터가 없어요."
    if len(photo) > MAX_PHOTO_DATA_LEN:
        return False, "사진이 너무 커요. 80KB 이하로 압축해서 올려 주세요."
    m = PHOTO_DATA_RE.match(photo)
    if not m:
        return False, "JPEG·PNG·WEBP 이미지 파일만 올릴 수 있어요."
    b64 = photo.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        return False, "사진 데이터를 읽을 수 없어요."
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        return False, "사진 용량이 너무 커요. 80KB 이하로 압축해서 올려 주세요."
    if not photo_magic_ok(m.group(1), raw):
        return False, "이미지 파일이 아니에요."
    return True, ""


def state_response(con, uid, today, **extra):
    payload = {
        "ok": True,
        "me": me_payload(con, uid, today),
        "leaderboard": leaderboard_payload(con, today),
        "party_goals": party_goals_payload(con, today),
    }
    payload.update(extra)
    return jsonify(payload)


# ---------------------------------------------------------------------------
# 1.2.0 — long-term goals & party co-op goals: helpers
# ---------------------------------------------------------------------------

def r2(v):
    n = round(float(v or 0) + 0.0, 2)
    return 0 if n == 0 else n


def _num(value, lo, hi):
    """A finite number within [lo, hi], or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or v in (float("inf"), float("-inf")):
        return None
    if v < lo or v > hi:
        return None
    return v


def parse_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        n = int(value)
        return n if n > 0 else None
    return None


def clean_title(value, max_len, code="bad_title"):
    if not isinstance(value, str):
        raise ApiError(code, "목표 제목을 입력해 주세요.")
    title = " ".join(value.split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in title):
        raise ApiError(code, "사용할 수 없는 문자가 들어 있어요.")
    if not (1 <= len(title) <= max_len):
        raise ApiError(code, "제목은 1~%d자로 입력해 주세요." % max_len)
    return title


def clean_emoji(value, default="🎯"):
    if not isinstance(value, str):
        return default
    s = "".join(ch for ch in value.strip() if ord(ch) >= 32 and ord(ch) != 127)
    if not s:
        return default
    return s[:GOAL_EMOJI_MAX]


def clean_unit(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError("bad_unit", "단위가 올바르지 않아요.")
    unit = " ".join(value.split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in unit):
        raise ApiError("bad_unit", "단위에 사용할 수 없는 문자가 들어 있어요.")
    if len(unit) > GOAL_UNIT_MAX:
        raise ApiError("bad_unit", "단위는 %d자까지 쓸 수 있어요." % GOAL_UNIT_MAX)
    return unit


def valid_date_str(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def days_since(start_date, today):
    try:
        d0 = date.fromisoformat(start_date)
        d1 = date.fromisoformat(today)
    except (TypeError, ValueError):
        return 1
    return max(1, (d1 - d0).days + 1)


def long_goal_payload(con, row, today):
    gtype = row["type"]
    target = max(0.0, float(row["target_value"] or 0))
    cur = max(0.0, float(row["current_value"] or 0))
    start = float(row["start_value"] or 0)
    completed = row["completed_at"] is not None
    days = None
    checked = False
    best = 0
    milestones = []
    next_ms = None
    reached = completed
    if gtype == "accumulate":
        start = 0.0
        prog = min(1.0, cur / target) if target > 0 else 0.0
    elif gtype == "weight":
        denom = target - start
        prog = (cur - start) / denom if denom != 0 else 0.0
    else:  # streak / D-Day counter — days counted from start_date in KST
        days = days_since(row["start_date"], today)
        cur = float(days)
        prog = min(1.0, days / target) if target > 0 else 0.0
        completed = False
        reached = bool(target > 0 and days >= target)
        best = max(int(row["best_days"] or 0), days)
        milestones = [m for m in STREAK_MILESTONES if best >= m]
        next_ms = next((m for m in STREAK_MILESTONES if best < m), None)
        checked = con.execute(
            "SELECT 1 FROM long_goal_logs WHERE goal_id = ? AND kind = 'check' AND day = ?",
            (row["id"], today),
        ).fetchone() is not None
        start = 0.0
    prog = max(0.0, min(1.0, prog))
    return {
        "id": row["id"],
        "type": gtype,
        "title": row["title"],
        "emoji": row["emoji"] or "🎯",
        "unit": row["unit"] or "",
        "target_value": r2(target),
        "current_value": r2(cur),
        "start_value": r2(start),
        "progress": round(prog, 4),
        "completed": completed,
        "reached": reached,
        "completed_at": row["completed_at"],
        "start_date": row["start_date"] if gtype == "streak" else None,
        "days": days,
        "checked_today": checked,
        "best_days": best if gtype == "streak" else 0,
        "milestones": milestones,
        "next_milestone": next_ms,
        "created_at": row["created_at"],
    }


def long_goals_payload(con, uid, today):
    rows = con.execute(
        "SELECT * FROM long_goals WHERE user_id = ? ORDER BY (completed_at IS NOT NULL), id", (uid,)
    ).fetchall()
    return [long_goal_payload(con, r, today) for r in rows]


def party_goals_payload(con, today):
    """Shared co-op goals for /api/load: public fields only, deterministic order, no photos."""
    rows = con.execute("SELECT * FROM party_goals ORDER BY (completed_at IS NOT NULL), id").fetchall()
    if not rows:
        return []
    equipped_all = _equipped_map(con)
    users = {}
    for u in con.execute(
        "SELECT user_id, nickname, avatar_skin, avatar_hair, avatar_hair_color, avatar_gender FROM users"
    ).fetchall():
        users[u["user_id"]] = u
    logs_by_goal = {}
    for l in con.execute(
        "SELECT goal_id, user_id, SUM(amount) AS total FROM party_goal_logs GROUP BY goal_id, user_id"
    ).fetchall():
        logs_by_goal.setdefault(l["goal_id"], []).append(l)
    rewards_by_goal = {}
    for r in con.execute("SELECT goal_id, user_id FROM party_goal_rewards").fetchall():
        rewards_by_goal.setdefault(r["goal_id"], set()).add(r["user_id"])

    out = []
    for row in rows:
        gid = row["id"]
        target = max(0.0, float(row["target_value"] or 0))
        cur = max(0.0, float(row["current_value"] or 0))
        glogs = logs_by_goal.get(gid, [])
        total_all = sum(max(0.0, float(l["total"] or 0)) for l in glogs)
        rewarded_set = rewards_by_goal.get(gid, set())
        parts = []
        for l in glogs:
            puid = l["user_id"]
            u = users.get(puid)
            total = max(0.0, float(l["total"] or 0))
            parts.append({
                "user_id": puid,
                "nickname": (u["nickname"] if u is not None and u["nickname"] else "모험가"),
                "avatar": clean_avatar(u["avatar_skin"], u["avatar_hair"], u["avatar_hair_color"], u["avatar_gender"]) if u is not None else dict(AVATAR_DEFAULTS),
                "equipped": equipped_all.get(puid, empty_equipped()),
                "total": r2(total),
                "share": round(total / total_all, 4) if total_all > 0 else 0.0,
                "rewarded": puid in rewarded_set,
            })
        parts.sort(key=lambda p: (-p["total"], p["user_id"]))
        creator = users.get(row["created_by"])
        out.append({
            "id": gid,
            "title": row["title"],
            "emoji": row["emoji"] or "🤝",
            "unit": row["unit"] or "",
            "target_value": r2(target),
            "current_value": r2(cur),
            "progress": round(min(1.0, cur / target), 4) if target > 0 else 0.0,
            "completed": row["completed_at"] is not None,
            "completed_at": row["completed_at"],
            "deadline": row["deadline"],
            "created_by": row["created_by"],
            "created_by_nickname": (creator["nickname"] if creator is not None and creator["nickname"] else "모험가"),
            "created_at": row["created_at"],
            "participants": parts,
        })
    return out


# ---------------------------------------------------------------------------
# Routes — 페이지 · PWA
# ---------------------------------------------------------------------------

@app.get("/")
def index_page():
    resp = send_from_directory(BASE_DIR, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/sw.js")
def service_worker():
    resp = send_from_directory(BASE_DIR, "sw.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/manifest.webmanifest")
def manifest_webmanifest():
    resp = send_from_directory(os.path.join(BASE_DIR, "static"), "manifest.json", mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/healthz")
def healthz():
    return jsonify(ok=True, version=APP_VERSION)


# ---------------------------------------------------------------------------
# Routes — 자체 인증 (회원가입 · 로그인 · 로그아웃) · 파티 합류
# ---------------------------------------------------------------------------

def _valid_username(raw):
    name = " ".join(str(raw or "").split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return None
    if not (USERNAME_MIN <= len(name) <= NICK_MAX):
        return None
    if any(ch in name for ch in "<>\"'\\/"):
        return None
    return name


def _grant_party_bonus(con, member_id, owner_row):
    """멤버가 파티에 합류할 때 방장에게 초대 보너스 코인을 지급한다(멤버 1명당 1회, 정원 제한)."""
    owner_id = owner_row["user_id"]
    already = con.execute("SELECT 1 FROM party_bonuses WHERE member_id = ?", (member_id,)).fetchone()
    if already is not None:
        return False, "already_joined"
    count = con.execute(
        "SELECT COUNT(*) AS n FROM party_bonuses WHERE owner_id = ?", (owner_id,)
    ).fetchone()["n"]
    if count >= PARTY_INVITE_MAX:
        return False, "party_full"
    con.execute(
        "INSERT INTO party_bonuses(member_id, owner_id, bonus_coins, created_at) VALUES(?,?,?,?)",
        (member_id, owner_id, PARTY_INVITE_BONUS, now_iso()),
    )
    con.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (PARTY_INVITE_BONUS, owner_id))
    return True, None


@app.post("/api/auth/register")
def api_auth_register():
    data = body_json()
    username = _valid_username(data.get("username"))
    if username is None:
        return err("bad_username", "닉네임(아이디)은 %d~%d자로 입력해 주세요." % (USERNAME_MIN, NICK_MAX))
    password = data.get("password")
    if not isinstance(password, str) or not (PASSWORD_MIN <= len(password) <= PASSWORD_MAX):
        return err("bad_password", "비밀번호는 %d자 이상으로 입력해 주세요." % PASSWORD_MIN)
    gender = data.get("avatar_gender")
    if gender not in AVATAR_GENDERS:
        gender = AVATAR_DEFAULTS["gender"]
    party_code = normalize_invite_code(data.get("party_code"))
    login_id = normalize_login(username)
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                if con.execute(
                    "SELECT 1 FROM users WHERE login_id = ? COLLATE NOCASE", (login_id,)
                ).fetchone() is not None:
                    raise ApiError("username_taken", "이미 사용 중인 닉네임(아이디)이에요. 다른 이름을 쓰거나 로그인해 주세요.", 409)
                owner_row = None
                if party_code:
                    owner_row = con.execute(
                        "SELECT user_id, nickname FROM users WHERE invite_code = ? COLLATE NOCASE", (party_code,)
                    ).fetchone()
                    if owner_row is None:
                        raise ApiError("bad_party_code", "초대 코드를 찾을 수 없어요. 코드를 확인하거나 비워 두고 가입해 주세요.", 400)
                    cnt = con.execute(
                        "SELECT COUNT(*) AS n FROM party_bonuses WHERE owner_id = ?", (owner_row["user_id"],)
                    ).fetchone()["n"]
                    if cnt >= PARTY_INVITE_MAX:
                        raise ApiError("party_full", "이 파티는 정원(%d명)이 가득 찼어요. 코드를 비우고 가입해 주세요." % PARTY_INVITE_MAX, 400)
                uid = new_user_id()
                coins = WELCOME_COINS + (PARTY_WELCOME_BONUS if owner_row is not None else 0)
                con.execute(
                    "INSERT INTO users(user_id, nickname, xp, coins, created_at, avatar_skin, avatar_hair, avatar_hair_color, avatar_gender, role, "
                    "login_id, password_hash, invite_code, invited_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uid, username, 0, coins, now_iso(),
                        AVATAR_DEFAULTS["skin"], AVATAR_DEFAULTS["hair"], AVATAR_DEFAULTS["hair_color"], gender, "owner",
                        login_id, generate_password_hash(password, method=PASSWORD_HASH_METHOD),
                        new_invite_code(con), owner_row["user_id"] if owner_row is not None else None,
                    ),
                )
                party_welcome = 0
                party_for_owner = 0
                if owner_row is not None:
                    granted, _reason = _grant_party_bonus(con, uid, owner_row)
                    if granted:
                        party_welcome = PARTY_WELCOME_BONUS
                        party_for_owner = PARTY_INVITE_BONUS
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        start_session(uid)
        return state_response(
            con, uid, today,
            registered=True,
            welcome_granted=WELCOME_COINS,
            party_welcome_bonus=party_welcome,
            party_bonus_granted=party_for_owner,
            party_owner_id=owner_row["user_id"] if (owner_row is not None and party_for_owner) else None,
        )
    finally:
        con.close()


@app.post("/api/auth/login")
def api_auth_login():
    data = body_json()
    username = " ".join(str(data.get("username") or "").split())
    password = data.get("password")
    if not username or not isinstance(password, str) or not password:
        return err("bad_request", "닉네임(아이디)과 비밀번호를 입력해 주세요.")
    key = _client_key() + "|" + normalize_login(username)
    if login_blocked(key):
        return err("too_many_attempts", "로그인 시도가 너무 많아요. 10분 후에 다시 시도해 주세요.", 429)
    today = kst_today()
    con = connect()
    try:
        rows = con.execute(
            "SELECT user_id, password_hash FROM users WHERE login_id = ? COLLATE NOCASE",
            (normalize_login(username),),
        ).fetchall()
        if not rows:
            rows = con.execute(
                "SELECT user_id, password_hash FROM users WHERE nickname = ?", (username,)
            ).fetchall()
        matched = None
        for r in rows:
            if not r["password_hash"]:
                continue
            try:
                if check_password_hash(r["password_hash"], password):
                    matched = r["user_id"]
                    break
            except ValueError:
                continue
        if matched is None:
            login_record_fail(key)
            return err("bad_credentials", "닉네임(아이디) 또는 비밀번호가 올바르지 않아요.", 401)
        login_clear(key)
        start_session(matched)
        return state_response(con, matched, today, logged_in=True)
    finally:
        con.close()


@app.post("/api/auth/logout")
def api_auth_logout():
    session.clear()
    return jsonify(ok=True, logged_out=True)


@app.get("/api/auth/me")
def api_auth_me():
    uid = req_user()
    if not uid:
        return jsonify(ok=True, authenticated=False)
    today = kst_today()
    con = connect()
    try:
        row = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
        if row is None:
            session.clear()
            return jsonify(ok=True, authenticated=False)
        return jsonify(
            ok=True,
            authenticated=True,
            me=me_payload(con, uid, today),
            leaderboard=leaderboard_payload(con, today),
            party_goals=party_goals_payload(con, today),
        )
    finally:
        con.close()


@app.post("/api/party/join")
def api_party_join():
    uid = req_user()
    if not uid:
        return err("auth_required", "로그인이 필요해요. 로그인 후 이용해 주세요.", 401)
    code = normalize_invite_code(body_json().get("code"))
    if not code:
        return err("bad_party_code", "초대 코드를 입력해 주세요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                me_row = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if me_row is None:
                    raise ApiError("auth_required", "로그인이 필요해요. 다시 로그인해 주세요.", 401)
                owner_row = con.execute(
                    "SELECT user_id, nickname FROM users WHERE invite_code = ? COLLATE NOCASE", (code,)
                ).fetchone()
                if owner_row is None:
                    raise ApiError("bad_party_code", "초대 코드를 찾을 수 없어요. 코드를 다시 확인해 주세요.", 404)
                if owner_row["user_id"] == uid:
                    raise ApiError("self_party", "내 초대 코드예요. 친구에게 공유해 주세요!", 400)
                granted, reason = _grant_party_bonus(con, uid, owner_row)
                if not granted:
                    if reason == "already_joined":
                        raise ApiError("already_joined", "이미 파티에 합류했어요.", 409)
                    raise ApiError("party_full", "이 파티는 정원(%d명)이 가득 찼어요." % PARTY_INVITE_MAX, 400)
                con.execute("UPDATE users SET coins = coins + ? WHERE user_id = ?", (PARTY_WELCOME_BONUS, uid))
                con.execute("UPDATE users SET invited_by = ? WHERE user_id = ?", (owner_row["user_id"], uid))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(
            con, uid, today,
            joined_party=True,
            party_welcome_bonus=PARTY_WELCOME_BONUS,
            party_bonus_granted=PARTY_INVITE_BONUS,
            party_owner_id=owner_row["user_id"],
        )
    finally:
        con.close()


@app.get("/api/load")
def api_load():
    """Shared catalog + leaderboard for a signed-in user. No personal data, no photos."""
    today = kst_today()
    con = connect()
    try:
        board = leaderboard_payload(con, today)
        party_goals = party_goals_payload(con, today)
    finally:
        con.close()
    return jsonify(
        ok=True,
        meta={"version": APP_VERSION, "catalog_version": CATALOG_VERSION, "today": today},
        categories=CATEGORIES,
        difficulty=DIFFICULTY,
        economy={
            "welcome_coins": WELCOME_COINS,
            "max_custom": MAX_CUSTOM,
            "nickname_max": NICK_MAX,
            "title_max": TITLE_MAX,
            "party_invite_bonus": PARTY_INVITE_BONUS,
            "party_welcome_bonus": PARTY_WELCOME_BONUS,
            "party_invite_max": PARTY_INVITE_MAX,
            "invite_code_len": INVITE_LEN,
        },
        defaults={"avatar": DEFAULT_AVATAR, "outfit": DEFAULT_OUTFIT, **AVATAR_DEFAULTS},
        avatars={
            "genders": [{"id": "male", "name": "남자"}, {"id": "female", "name": "여자"}],
            "skins": [{"id": "light", "name": "밝은 살구"}, {"id": "warm", "name": "따뜻한 베이지"},
                      {"id": "tan", "name": "건강한 태닝"}, {"id": "deep", "name": "초콜릿"}],
            "hairs": [{"id": "short", "name": "숏컷"}, {"id": "bob", "name": "단발"},
                      {"id": "long", "name": "장발"}, {"id": "wave", "name": "웨이브"}],
            "hair_colors": [{"id": "black", "name": "흑발"}, {"id": "brown", "name": "갈색"},
                            {"id": "blonde", "name": "금발"}, {"id": "pink", "name": "핑크"},
                            {"id": "sky", "name": "하늘"}],
            "defaults": AVATAR_DEFAULTS,
        },
        photo_rules={
            "max_side": 640,
            "max_data_chars": 80 * 1024,
            "jpeg_quality": 0.72,
            "server_max_chars": MAX_PHOTO_DATA_LEN,
        },
        starter=STARTER_IDS,
        challenges=CHALLENGES,
        shop=ITEMS,
        leaderboard=board,
        goal_rules={
            "long_goal_max": LONG_GOAL_MAX,
            "accumulate_complete": GOAL_REWARD_ACCUMULATE,
            "weight_complete": GOAL_REWARD_WEIGHT,
            "streak_daily": GOAL_REWARD_STREAK_DAILY,
            "streak_milestones": list(STREAK_MILESTONES),
            "party_log": PARTY_LOG_REWARD,
            "party_log_daily_reward_cap": PARTY_LOG_DAILY_REWARD_CAP,
            "party_log_daily_max": PARTY_LOG_DAILY_MAX,
            "party_log_max_amount": PARTY_LOG_MAX_AMOUNT,
            "party_clear": PARTY_CLEAR_REWARD,
            "party_goal_max": PARTY_GOAL_MAX,
        },
        goal_templates=LONG_GOAL_TEMPLATES,
        party_templates=PARTY_GOAL_TEMPLATES,
        party_goals=party_goals,
    )


@app.get("/api/me")
def api_me():
    today = kst_today()
    uid = req_user()
    if not uid:
        return err("auth_required", "로그인이 필요해요. 로그인 후 이용해 주세요.", 401)
    con = connect()
    try:
        return jsonify(ok=True, guest=False, me=me_payload(con, uid, today))
    finally:
        con.close()


@app.post("/api/profile")
def api_profile():
    uid = req_user()
    if not uid:
        return err("auth_required", "로그인이 필요해요. 로그인 후 이용해 주세요.", 401)
    data = body_json()
    nick = data.get("nickname")
    if not isinstance(nick, str):
        return err("bad_nickname", "닉네임을 입력해 주세요.")
    nick = " ".join(nick.split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in nick):
        return err("bad_nickname", "사용할 수 없는 문자가 들어 있어요.")
    if not (1 <= len(nick) <= NICK_MAX):
        return err("bad_nickname", "닉네임은 1~%d자로 입력해 주세요." % NICK_MAX)

    # Free avatar look — whitelist only.
    avatar_updates = {}
    for field, allowed in (
        ("avatar_gender", AVATAR_GENDERS),
        ("avatar_skin", AVATAR_SKINS),
        ("avatar_hair", AVATAR_HAIRS),
        ("avatar_hair_color", AVATAR_HAIR_COLORS),
    ):
        if field in data and data[field] is not None:
            val = data[field]
            if not isinstance(val, str) or val not in allowed:
                return err("bad_avatar", "아바타 설정 값이 올바르지 않아요.")
            avatar_updates[field] = val

    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                row = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if row is None:
                    raise ApiError("auth_required", "로그인이 필요해요. 다시 로그인해 주세요.", 401)
                con.execute("UPDATE users SET nickname = ? WHERE user_id = ?", (nick, uid))
                # Look changes are free; welcome/party coins are never re-granted here.
                for field in ("avatar_gender", "avatar_skin", "avatar_hair", "avatar_hair_color"):
                    if field in avatar_updates:
                        con.execute(
                            "UPDATE users SET %s = ? WHERE user_id = ?" % field,
                            (avatar_updates[field], uid),
                        )
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today)
    finally:
        con.close()


@app.post("/api/challenges/toggle")
def api_toggle_challenge():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    cid = body_json().get("challenge_id")
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                ch = resolve_challenge(con, uid, cid)
                if ch is None:
                    raise ApiError("not_found", "존재하지 않는 챌린지예요.", 404)
                sel = con.execute(
                    "SELECT 1 FROM selected WHERE user_id = ? AND challenge_id = ?", (uid, cid)
                ).fetchone()
                reverted = False
                if sel is not None:
                    con.execute("DELETE FROM selected WHERE user_id = ? AND challenge_id = ?", (uid, cid))
                    rdxp, rdcoins, had_check, had_photo = take_today_check(con, uid, today, cid)
                    reverted = had_check or had_photo
                    if reverted:
                        apply_delta(con, uid, -rdxp, -rdcoins)
                    selected_now = False
                else:
                    con.execute(
                        "INSERT INTO selected(user_id, challenge_id, added_at) VALUES(?,?,?)",
                        (uid, cid, now_iso()),
                    )
                    selected_now = True
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, selected=selected_now, today_reverted=reverted)
    finally:
        con.close()


@app.post("/api/challenges/custom")
def api_custom_create():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    title = data.get("title")
    category = data.get("category")
    difficulty = data.get("difficulty")
    if not isinstance(title, str):
        return err("bad_title", "챌린지 제목을 입력해 주세요.")
    title = " ".join(title.split())
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in title):
        return err("bad_title", "사용할 수 없는 문자가 들어 있어요.")
    if not (1 <= len(title) <= TITLE_MAX):
        return err("bad_title", "제목은 1~%d자로 입력해 주세요." % TITLE_MAX)
    if category not in CATEGORY_BY_ID:
        return err("bad_category", "카테고리를 골라 주세요.")
    if difficulty not in DIFFICULTY:
        return err("bad_difficulty", "난이도를 골라 주세요.")

    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                cnt = con.execute(
                    "SELECT COUNT(*) AS n FROM custom_challenges WHERE user_id = ?", (uid,)
                ).fetchone()["n"]
                if cnt >= MAX_CUSTOM:
                    raise ApiError("too_many", "나만의 챌린지는 최대 %d개까지 만들 수 있어요." % MAX_CUSTOM, 400)
                cur = con.execute(
                    "INSERT INTO custom_challenges(user_id, title, category, difficulty, created_at) VALUES(?,?,?,?,?)",
                    (uid, title, category, difficulty, now_iso()),
                )
                cid = "custom:%d" % cur.lastrowid
                con.execute(
                    "INSERT OR IGNORE INTO selected(user_id, challenge_id, added_at) VALUES(?,?,?)",
                    (uid, cid, now_iso()),
                )
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, created=cid)
    finally:
        con.close()


@app.post("/api/challenges/custom/delete")
def api_custom_delete():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    cid = body_json().get("challenge_id")
    if not isinstance(cid, str) or not cid.startswith("custom:"):
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    try:
        rid = int(cid.split(":", 1)[1])
    except (ValueError, IndexError):
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                row = con.execute(
                    "SELECT id FROM custom_challenges WHERE id = ? AND user_id = ?", (rid, uid)
                ).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 챌린지예요.", 404)
                rdxp, rdcoins, had_check, had_photo = take_today_check(con, uid, today, cid)
                reverted = had_check or had_photo
                if reverted:
                    apply_delta(con, uid, -rdxp, -rdcoins)
                con.execute("DELETE FROM selected WHERE user_id = ? AND challenge_id = ?", (uid, cid))
                con.execute("DELETE FROM custom_challenges WHERE id = ? AND user_id = ?", (rid, uid))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, deleted=cid, today_reverted=reverted)
    finally:
        con.close()


@app.post("/api/check")
def api_check():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    cid = body_json().get("challenge_id")
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT xp, coins FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                ch = resolve_challenge(con, uid, cid)
                if ch is None:
                    raise ApiError("not_found", "존재하지 않는 챌린지예요.", 404)
                sel = con.execute(
                    "SELECT 1 FROM selected WHERE user_id = ? AND challenge_id = ?", (uid, cid)
                ).fetchone()
                if sel is None:
                    raise ApiError("not_selected", "오늘 목록에 담은 챌린지만 체크할 수 있어요.", 409)
                reward = DIFFICULTY[ch["difficulty"]]
                old_level = level_from_xp(max(0, u["xp"]))
                existing = con.execute(
                    "SELECT xp, coins FROM checks WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                ).fetchone()
                existing_photo = con.execute(
                    "SELECT 1 FROM check_photos WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                ).fetchone()
                if existing is not None or existing_photo is not None:
                    rdxp, rdcoins, _had_check, _had_photo = take_today_check(con, uid, today, cid)
                    dxp = -rdxp
                    dcoins = -rdcoins
                    checked = False
                else:
                    con.execute(
                        "INSERT INTO checks(user_id, day, challenge_id, xp, coins, created_at) VALUES(?,?,?,?,?,?)",
                        (uid, today, cid, reward["xp"], reward["coins"], now_iso()),
                    )
                    dxp = reward["xp"]
                    dcoins = reward["coins"]
                    checked = True
                apply_delta(con, uid, dxp, dcoins)
                new_xp = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()["xp"]
                new_level = level_from_xp(new_xp)
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        leveled_up = bool(checked and new_level > old_level)
        return state_response(
            con,
            uid,
            today,
            checked=checked,
            delta_xp=dxp,
            delta_coins=dcoins,
            leveled_up=leveled_up,
            old_level=old_level,
            new_level=new_level,
        )
    finally:
        con.close()


@app.get("/api/check/photo")
def api_check_photo_get():
    """Fetch one of my own proof photos for today (kept out of /api/load on purpose)."""
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    cid = request.args.get("challenge_id") or ""
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        row = con.execute(
            "SELECT photo_data, bonus_xp, bonus_coins FROM check_photos "
            "WHERE user_id = ? AND day = ? AND challenge_id = ?",
            (uid, today, cid),
        ).fetchone()
        if row is None:
            return err("not_found", "오늘 올린 인증사진이 없어요.", 404)
        return jsonify(
            ok=True,
            challenge_id=cid,
            day=today,
            photo_data=row["photo_data"],
            bonus_xp=row["bonus_xp"],
            bonus_coins=row["bonus_coins"],
        )
    finally:
        con.close()


@app.post("/api/check/photo")
def api_check_photo():
    """Upload a proof photo for today's challenge and grant the photo bonus.

    - not checked yet today → completes the check AND grants base + photo bonus
    - checked without a photo → grants only the photo bonus difference
    - already has a photo today → replaces the photo, no extra reward
    """
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    cid = data.get("challenge_id")
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    photo = data.get("photo_data")
    ok_photo, photo_msg = validate_photo_data(photo)
    if not ok_photo:
        return err("bad_photo", photo_msg)

    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT xp, coins FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                ch = resolve_challenge(con, uid, cid)
                if ch is None:
                    raise ApiError("not_found", "존재하지 않는 챌린지예요.", 404)
                sel = con.execute(
                    "SELECT 1 FROM selected WHERE user_id = ? AND challenge_id = ?", (uid, cid)
                ).fetchone()
                if sel is None:
                    raise ApiError("not_selected", "오늘 목록에 담은 챌린지만 인증사진을 올릴 수 있어요.", 409)
                reward = DIFFICULTY[ch["difficulty"]]
                bx = int(reward["photo_xp"])
                bc = int(reward["photo_coins"])
                chk = con.execute(
                    "SELECT xp, coins FROM checks WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                ).fetchone()
                ph = con.execute(
                    "SELECT 1 FROM check_photos WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                ).fetchone()
                old_level = level_from_xp(max(0, u["xp"]))
                checked_now = False
                added_bonus = False
                replaced = False
                if chk is None and ph is None:
                    con.execute(
                        "INSERT INTO checks(user_id, day, challenge_id, xp, coins, created_at) VALUES(?,?,?,?,?,?)",
                        (uid, today, cid, reward["xp"], reward["coins"], now_iso()),
                    )
                    con.execute(
                        "INSERT INTO check_photos(user_id, day, challenge_id, photo_data, bonus_xp, bonus_coins, created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (uid, today, cid, photo, bx, bc, now_iso()),
                    )
                    dxp = int(reward["xp"]) + bx
                    dcoins = int(reward["coins"]) + bc
                    checked_now = True
                    added_bonus = True
                elif ph is None:
                    con.execute(
                        "INSERT INTO check_photos(user_id, day, challenge_id, photo_data, bonus_xp, bonus_coins, created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (uid, today, cid, photo, bx, bc, now_iso()),
                    )
                    dxp = bx
                    dcoins = bc
                    added_bonus = True
                else:
                    con.execute(
                        "UPDATE check_photos SET photo_data = ?, created_at = ? "
                        "WHERE user_id = ? AND day = ? AND challenge_id = ?",
                        (photo, now_iso(), uid, today, cid),
                    )
                    dxp = 0
                    dcoins = 0
                    replaced = True
                if dxp or dcoins:
                    apply_delta(con, uid, dxp, dcoins)
                new_xp = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()["xp"]
                new_level = level_from_xp(max(0, new_xp))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        leveled_up = bool(dxp > 0 and new_level > old_level)
        return state_response(
            con, uid, today,
            photo=cid,
            checked=checked_now,
            added_bonus=added_bonus,
            replaced=replaced,
            delta_xp=dxp,
            delta_coins=dcoins,
            bonus_xp=bx,
            bonus_coins=bc,
            leveled_up=leveled_up,
            old_level=old_level,
            new_level=new_level,
        )
    finally:
        con.close()


@app.post("/api/check/photo/remove")
def api_check_photo_remove():
    """Remove today's proof photo and take its bonus back (the check itself stays)."""
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    cid = body_json().get("challenge_id")
    if not isinstance(cid, str) or not cid or len(cid) > 64:
        return err("bad_request", "챌린지 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                ph = con.execute(
                    "SELECT bonus_xp, bonus_coins FROM check_photos "
                    "WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                ).fetchone()
                if ph is None:
                    raise ApiError("not_found", "오늘 올린 인증사진이 없어요.", 404)
                con.execute(
                    "DELETE FROM check_photos WHERE user_id = ? AND day = ? AND challenge_id = ?",
                    (uid, today, cid),
                )
                dxp = -int(ph["bonus_xp"])
                dcoins = -int(ph["bonus_coins"])
                apply_delta(con, uid, dxp, dcoins)
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, photo_removed=cid, delta_xp=dxp, delta_coins=dcoins)
    finally:
        con.close()


@app.post("/api/shop/buy")
def api_shop_buy():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    item_id = body_json().get("item_id")
    item = ITEM_BY_ID.get(item_id) if isinstance(item_id, str) else None
    if item is None:
        return err("not_found", "존재하지 않는 아이템이에요.", 404)
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT coins FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                owned = con.execute(
                    "SELECT 1 FROM items_owned WHERE user_id = ? AND item_id = ?", (uid, item_id)
                ).fetchone()
                if owned is not None:
                    raise ApiError("already_owned", "이미 보유한 아이템이에요.", 409)
                coins = max(0, u["coins"])
                if coins < item["price"]:
                    raise ApiError(
                        "insufficient_coins",
                        "코인이 %d개 부족해요." % (item["price"] - coins),
                        400,
                        need=item["price"] - coins,
                    )
                con.execute(
                    "INSERT INTO items_owned(user_id, item_id, bought_at) VALUES(?,?,?)",
                    (uid, item_id, now_iso()),
                )
                con.execute(
                    "UPDATE users SET coins = coins - ? WHERE user_id = ? AND coins >= ?",
                    (item["price"], uid, item["price"]),
                )
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, bought=item_id)
    finally:
        con.close()


@app.post("/api/shop/equip")
def api_shop_equip():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    item_id = data.get("item_id")
    item = ITEM_BY_ID.get(item_id) if isinstance(item_id, str) else None
    if item is None:
        return err("not_found", "존재하지 않는 아이템이에요.", 404)
    on = data.get("on", True)
    if not isinstance(on, bool):
        return err("bad_request", "요청 형식이 올바르지 않아요.")
    slot = item["kind"]
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                owned = con.execute(
                    "SELECT 1 FROM items_owned WHERE user_id = ? AND item_id = ?", (uid, item_id)
                ).fetchone()
                if owned is None:
                    raise ApiError("not_owned", "아직 보유하지 않은 아이템이에요.", 400)
                if on:
                    con.execute(
                        "INSERT OR REPLACE INTO equipped(user_id, slot, item_id) VALUES(?,?,?)",
                        (uid, slot, item_id),
                    )
                else:
                    con.execute(
                        "DELETE FROM equipped WHERE user_id = ? AND slot = ? AND item_id = ?",
                        (uid, slot, item_id),
                    )
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, equipped_change={"item_id": item_id, "on": on})
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1.2.0 — Long-term goals (중장기 목표) routes
# ---------------------------------------------------------------------------

@app.post("/api/goals")
def api_goal_create():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    today = kst_today()
    con = None
    try:
        tpl = None
        if data.get("template_id") is not None:
            tid = data.get("template_id")
            tpl = next((t for t in LONG_GOAL_TEMPLATES if t["id"] == tid), None) if isinstance(tid, str) else None
            if tpl is None:
                raise ApiError("bad_template", "존재하지 않는 목표 템플릿이에요.")

        def pick(field, default=None):
            if field in data and data[field] is not None:
                return data[field]
            if tpl is not None and field in tpl and tpl[field] is not None:
                return tpl[field]
            return default

        gtype = pick("type")
        if gtype not in LONG_GOAL_TYPES:
            raise ApiError("bad_type", "목표 유형을 골라 주세요.")
        title = clean_title(pick("title"), GOAL_TITLE_MAX)
        emoji = clean_emoji(pick("emoji", "🎯"))
        unit = clean_unit(pick("unit", ""))
        target = start = current = 0.0
        start_date = None
        if gtype == "accumulate":
            target = _num(pick("target_value"), 0.01, 1e9)
            if target is None:
                raise ApiError("bad_target", "목표치를 0보다 큰 숫자로 입력해 주세요.")
            current = _num(pick("current_value", 0), 0, 1e9)
            if current is None or current >= target:
                raise ApiError("bad_target", "현재 값은 목표치보다 작아야 해요.")
            target, current = r2(target), r2(current)
        elif gtype == "weight":
            start = _num(pick("start_value"), 1, 1000)
            target = _num(pick("target_value"), 1, 1000)
            if start is None or target is None:
                raise ApiError("bad_weight", "체중은 1~1000kg 사이 숫자로 입력해 주세요.")
            if not unit:
                unit = "kg"
            current = _num(pick("current_value", start), 1, 1000)
            if current is None:
                raise ApiError("bad_weight", "현재 체중을 숫자로 입력해 주세요.")
            if start == target:
                raise ApiError("bad_weight", "목표 체중은 시작 체중과 달라야 해요.")
            if (target < start and current <= target) or (target > start and current >= target):
                raise ApiError("bad_weight", "이미 목표 체중에 도달했어요. 다른 목표 체중을 정해 주세요.")
            start, target, current = r2(start), r2(target), r2(current)
        else:  # streak — 절제·D-Day 카운터
            start_date = pick("start_date", today)
            if not valid_date_str(start_date):
                raise ApiError("bad_date", "시작일이 올바르지 않아요.")
            if start_date > today:
                raise ApiError("bad_date", "시작일은 오늘 이전이어야 해요.")
            if date.fromisoformat(today).toordinal() - date.fromisoformat(start_date).toordinal() > 3650:
                raise ApiError("bad_date", "시작일은 최근 10년 이내로 정해 주세요.")
            tval = pick("target_value", 0)
            target = _num(tval if tval is not None else 0, 0, STREAK_TARGET_MAX)
            if target is None:
                raise ApiError("bad_target", "목표 일수는 0~3650 사이 숫자로 입력해 주세요.")
            target = r2(target)
            if not unit:
                unit = "일"

        con = connect()
        with immediate(con):
            u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
            if u is None:
                raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
            cnt = con.execute("SELECT COUNT(*) AS n FROM long_goals WHERE user_id = ?", (uid,)).fetchone()["n"]
            if cnt >= LONG_GOAL_MAX:
                raise ApiError("too_many", "중장기 목표는 최대 %d개까지 만들 수 있어요." % LONG_GOAL_MAX, 400)
            cur = con.execute(
                "INSERT INTO long_goals(user_id, type, title, emoji, unit, target_value, current_value, start_value, start_date, best_days, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (uid, gtype, title, emoji, unit, target, current, start, start_date, 0, now_iso()),
            )
            gid = cur.lastrowid
            row = con.execute("SELECT * FROM long_goals WHERE id = ?", (gid,)).fetchone()
            goal = long_goal_payload(con, row, today)
        return state_response(con, uid, today, goal_id=gid, goal=goal)
    except ApiError as e:
        return err(e.code, e.message, e.status, **e.extra)
    finally:
        if con is not None:
            con.close()


@app.post("/api/goals/log")
def api_goal_log():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    gid = parse_id(data.get("goal_id"))
    if gid is None:
        return err("bad_request", "목표 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                row = con.execute(
                    "SELECT * FROM long_goals WHERE id = ? AND user_id = ?", (gid, uid)
                ).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 목표예요.", 404)
                gtype = row["type"]
                old_level = level_from_xp(max(0, u["xp"]))
                dxp = dcoins = 0
                completed_now = False
                if gtype == "accumulate":
                    if row["completed_at"] is not None:
                        raise ApiError("already_completed", "이미 달성한 목표예요.", 409)
                    amount = _num(data.get("amount"), 0.01, 1e9)
                    if amount is None:
                        raise ApiError("bad_amount", "추가할 양을 0보다 큰 숫자로 입력해 주세요.")
                    amount = r2(amount)
                    new_cur = r2(float(row["current_value"] or 0) + amount)
                    con.execute("UPDATE long_goals SET current_value = ? WHERE id = ?", (new_cur, gid))
                    con.execute(
                        "INSERT INTO long_goal_logs(goal_id, user_id, kind, day, amount, created_at) VALUES(?,?,?,?,?,?)",
                        (gid, uid, "add", today, amount, now_iso()),
                    )
                    if new_cur >= float(row["target_value"] or 0):
                        con.execute("UPDATE long_goals SET completed_at = ? WHERE id = ?", (now_iso(), gid))
                        dxp = GOAL_REWARD_ACCUMULATE["xp"]
                        dcoins = GOAL_REWARD_ACCUMULATE["coins"]
                        completed_now = True
                elif gtype == "weight":
                    if row["completed_at"] is not None:
                        raise ApiError("already_completed", "이미 달성한 목표예요.", 409)
                    value = _num(data.get("value"), 1, 1000)
                    if value is None:
                        raise ApiError("bad_value", "현재 체중을 1~1000kg 사이 숫자로 입력해 주세요.")
                    value = r2(value)
                    con.execute("UPDATE long_goals SET current_value = ? WHERE id = ?", (value, gid))
                    con.execute(
                        "INSERT INTO long_goal_logs(goal_id, user_id, kind, day, amount, created_at) VALUES(?,?,?,?,?,?)",
                        (gid, uid, "weigh", today, value, now_iso()),
                    )
                    start = float(row["start_value"] or 0)
                    target = float(row["target_value"] or 0)
                    if (target < start and value <= target) or (target > start and value >= target):
                        con.execute("UPDATE long_goals SET completed_at = ? WHERE id = ?", (now_iso(), gid))
                        dxp = GOAL_REWARD_WEIGHT["xp"]
                        dcoins = GOAL_REWARD_WEIGHT["coins"]
                        completed_now = True
                else:  # streak — 오늘도 성공! 체크 (하루 1회)
                    already = con.execute(
                        "SELECT 1 FROM long_goal_logs WHERE goal_id = ? AND kind = 'check' AND day = ?",
                        (gid, today),
                    ).fetchone()
                    if already is not None:
                        raise ApiError("already_checked", "오늘은 이미 성공 체크를 했어요. 내일 다시 만나요!", 409)
                    days = days_since(row["start_date"], today)
                    best = max(int(row["best_days"] or 0), days)
                    con.execute(
                        "INSERT INTO long_goal_logs(goal_id, user_id, kind, day, amount, created_at) VALUES(?,?,?,?,?,?)",
                        (gid, uid, "check", today, 1, now_iso()),
                    )
                    con.execute("UPDATE long_goals SET best_days = ? WHERE id = ?", (best, gid))
                    dxp = GOAL_REWARD_STREAK_DAILY["xp"]
                    dcoins = GOAL_REWARD_STREAK_DAILY["coins"]
                if dxp or dcoins:
                    apply_delta(con, uid, dxp, dcoins)
                new_xp = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()["xp"]
                new_level = level_from_xp(max(0, new_xp))
                fresh = con.execute("SELECT * FROM long_goals WHERE id = ?", (gid,)).fetchone()
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(
            con, uid, today,
            goal_id=gid, goal_type=gtype, goal=long_goal_payload(con, fresh, today),
            delta_xp=dxp, delta_coins=dcoins, completed_now=completed_now,
            leveled_up=bool(dxp > 0 and new_level > old_level),
            old_level=old_level, new_level=new_level,
        )
    finally:
        con.close()


@app.post("/api/goals/reset")
def api_goal_reset():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    gid = parse_id(body_json().get("goal_id"))
    if gid is None:
        return err("bad_request", "목표 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                row = con.execute(
                    "SELECT * FROM long_goals WHERE id = ? AND user_id = ?", (gid, uid)
                ).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 목표예요.", 404)
                if row["type"] != "streak":
                    raise ApiError("bad_type", "절제·D-Day 목표만 처음부터 다시 시작할 수 있어요.")
                days = days_since(row["start_date"], today)
                best = max(int(row["best_days"] or 0), days)
                con.execute(
                    "UPDATE long_goals SET start_date = ?, best_days = ? WHERE id = ?", (today, best, gid)
                )
                fresh = con.execute("SELECT * FROM long_goals WHERE id = ?", (gid,)).fetchone()
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(
            con, uid, today,
            goal_id=gid, reset=True, best_days=best,
            goal=long_goal_payload(con, fresh, today),
        )
    finally:
        con.close()


@app.post("/api/goals/update")
def api_goal_update():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    gid = parse_id(data.get("goal_id"))
    if gid is None:
        return err("bad_request", "목표 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                row = con.execute(
                    "SELECT * FROM long_goals WHERE id = ? AND user_id = ?", (gid, uid)
                ).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 목표예요.", 404)
                gtype = row["type"]
                completed = row["completed_at"] is not None
                old_level = level_from_xp(max(0, u["xp"]))
                title = clean_title(data.get("title", row["title"]), GOAL_TITLE_MAX) if "title" in data else row["title"]
                emoji = clean_emoji(data.get("emoji", row["emoji"]), "🎯") if "emoji" in data else row["emoji"]
                unit = clean_unit(data.get("unit", row["unit"])) if "unit" in data else row["unit"]
                target = float(row["target_value"] or 0)
                current = float(row["current_value"] or 0)
                start = float(row["start_value"] or 0)
                start_date_val = row["start_date"]
                dxp = dcoins = 0
                completed_now = False
                if gtype == "accumulate":
                    if "target_value" in data:
                        if completed:
                            raise ApiError("already_completed", "이미 달성한 목표는 목표치를 바꿀 수 없어요.", 409)
                        t = _num(data.get("target_value"), 0.01, 1e9)
                        if t is None:
                            raise ApiError("bad_target", "목표치를 0보다 큰 숫자로 입력해 주세요.")
                        if t <= current:
                            raise ApiError("bad_target", "목표치는 현재 기록보다 커야 해요.")
                        target = t
                elif gtype == "weight":
                    weight_keys = ("start_value", "current_value", "target_value")
                    if completed and any(k in data for k in weight_keys):
                        raise ApiError("already_completed", "이미 달성한 목표는 체중을 바꿀 수 없어요.", 409)
                    if "start_value" in data:
                        start = _num(data.get("start_value"), 1, 1000)
                        if start is None:
                            raise ApiError("bad_weight", "체중은 1~1000kg 사이 숫자로 입력해 주세요.")
                    if "target_value" in data:
                        target = _num(data.get("target_value"), 1, 1000)
                        if target is None:
                            raise ApiError("bad_weight", "체중은 1~1000kg 사이 숫자로 입력해 주세요.")
                    if "current_value" in data:
                        current = _num(data.get("current_value"), 1, 1000)
                        if current is None:
                            raise ApiError("bad_weight", "체중은 1~1000kg 사이 숫자로 입력해 주세요.")
                    if start == target:
                        raise ApiError("bad_weight", "목표 체중은 시작 체중과 달라야 해요.")
                    if not completed and any(k in data for k in weight_keys):
                        if (target < start and current <= target) or (target > start and current >= target):
                            con.execute("UPDATE long_goals SET completed_at = ? WHERE id = ?", (now_iso(), gid))
                            dxp = GOAL_REWARD_WEIGHT["xp"]
                            dcoins = GOAL_REWARD_WEIGHT["coins"]
                            completed_now = True
                else:  # streak
                    if "start_date" in data:
                        sd = data.get("start_date")
                        if not valid_date_str(sd) or sd > today:
                            raise ApiError("bad_date", "시작일은 오늘 이전 날짜로 정해 주세요.")
                        start_date_val = sd
                    if "target_value" in data:
                        t = _num(data.get("target_value"), 0, STREAK_TARGET_MAX)
                        if t is None:
                            raise ApiError("bad_target", "목표 일수는 0~3650 사이 숫자로 입력해 주세요.")
                        target = t
                con.execute(
                    "UPDATE long_goals SET title = ?, emoji = ?, unit = ?, target_value = ?, current_value = ?, start_value = ?, start_date = ? WHERE id = ?",
                    (title, emoji, unit, r2(target), r2(current), r2(start), start_date_val, gid),
                )
                if dxp or dcoins:
                    apply_delta(con, uid, dxp, dcoins)
                new_xp = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()["xp"]
                new_level = level_from_xp(max(0, new_xp))
                fresh = con.execute("SELECT * FROM long_goals WHERE id = ?", (gid,)).fetchone()
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(
            con, uid, today,
            goal_id=gid, goal=long_goal_payload(con, fresh, today),
            delta_xp=dxp, delta_coins=dcoins, completed_now=completed_now,
            leveled_up=bool(dxp > 0 and new_level > old_level),
            old_level=old_level, new_level=new_level,
        )
    finally:
        con.close()


@app.post("/api/goals/delete")
def api_goal_delete():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    gid = parse_id(body_json().get("goal_id"))
    if gid is None:
        return err("bad_request", "목표 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                row = con.execute(
                    "SELECT id FROM long_goals WHERE id = ? AND user_id = ?", (gid, uid)
                ).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 목표예요.", 404)
                con.execute("DELETE FROM long_goal_logs WHERE goal_id = ?", (gid,))
                con.execute("DELETE FROM long_goals WHERE id = ? AND user_id = ?", (gid, uid))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, deleted_goal=gid)
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1.2.0 — Party co-op goals (파티 공동 목표) routes
# ---------------------------------------------------------------------------

@app.post("/api/party-goals")
def api_party_goal_create():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    today = kst_today()
    con = None
    try:
        tpl = None
        if data.get("template_id") is not None:
            tid = data.get("template_id")
            tpl = next((t for t in PARTY_GOAL_TEMPLATES if t["id"] == tid), None) if isinstance(tid, str) else None
            if tpl is None:
                raise ApiError("bad_template", "존재하지 않는 공동 목표 템플릿이에요.")

        def pick(field, default=None):
            if field in data and data[field] is not None:
                return data[field]
            if tpl is not None and field in tpl and tpl[field] is not None:
                return tpl[field]
            return default

        title = clean_title(pick("title"), GOAL_TITLE_MAX)
        emoji = clean_emoji(pick("emoji", "🤝"), "🤝")
        unit = clean_unit(pick("unit", ""))
        target = _num(pick("target_value"), 0.01, 1e9)
        if target is None:
            raise ApiError("bad_target", "목표치를 0보다 큰 숫자로 입력해 주세요.")
        deadline = data.get("deadline")
        if deadline in ("", None):
            deadline = None
        else:
            if not valid_date_str(deadline):
                raise ApiError("bad_date", "마감일이 올바르지 않아요.")
            if deadline < today:
                raise ApiError("bad_date", "마감일은 오늘 이후로 정해 주세요.")
            if date.fromisoformat(deadline).toordinal() - date.fromisoformat(today).toordinal() > 730:
                raise ApiError("bad_date", "마감일은 2년 이내로 정해 주세요.")

        con = connect()
        with immediate(con):
            u = con.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
            if u is None:
                raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
            cnt = con.execute("SELECT COUNT(*) AS n FROM party_goals").fetchone()["n"]
            if cnt >= PARTY_GOAL_MAX:
                raise ApiError("too_many", "공동 목표는 최대 %d개까지 만들 수 있어요." % PARTY_GOAL_MAX, 400)
            cur = con.execute(
                "INSERT INTO party_goals(created_by, title, emoji, unit, target_value, current_value, deadline, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (uid, title, emoji, unit, r2(target), 0, deadline, now_iso()),
            )
            gid = cur.lastrowid
        return state_response(con, uid, today, party_goal_id=gid)
    except ApiError as e:
        return err(e.code, e.message, e.status, **e.extra)
    finally:
        if con is not None:
            con.close()


@app.post("/api/party-goals/log")
def api_party_goal_log():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    data = body_json()
    gid = parse_id(data.get("goal_id"))
    if gid is None:
        return err("bad_request", "공동 목표 정보가 올바르지 않아요.")
    amount = _num(data.get("amount"), 0.01, PARTY_LOG_MAX_AMOUNT)
    if amount is None:
        return err("bad_amount", "기여량을 0보다 큰 숫자로 입력해 주세요. (한 번에 최대 %d)" % int(PARTY_LOG_MAX_AMOUNT))
    amount = r2(amount)
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                u = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()
                if u is None:
                    raise ApiError("no_profile", "먼저 닉네임을 정해 주세요.", 409)
                row = con.execute("SELECT * FROM party_goals WHERE id = ?", (gid,)).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 공동 목표예요.", 404)
                if row["completed_at"] is not None:
                    raise ApiError("already_completed", "이미 달성한 공동 목표예요.", 409)
                stat = con.execute(
                    "SELECT COUNT(*) AS n, COALESCE(SUM(rewarded), 0) AS r FROM party_goal_logs "
                    "WHERE goal_id = ? AND user_id = ? AND day = ?",
                    (gid, uid, today),
                ).fetchone()
                n_today = int(stat["n"])
                r_today = int(stat["r"])
                if n_today >= PARTY_LOG_DAILY_MAX:
                    raise ApiError("daily_limit", "오늘은 이 공동 목표에 %d번까지 기록할 수 있어요." % PARTY_LOG_DAILY_MAX, 400)
                rewarded = r_today < PARTY_LOG_DAILY_REWARD_CAP
                old_level = level_from_xp(max(0, u["xp"]))
                dxp = PARTY_LOG_REWARD["xp"] if rewarded else 0
                dcoins = PARTY_LOG_REWARD["coins"] if rewarded else 0
                new_cur = r2(float(row["current_value"] or 0) + amount)
                con.execute(
                    "INSERT INTO party_goal_logs(goal_id, user_id, day, amount, rewarded, created_at) VALUES(?,?,?,?,?,?)",
                    (gid, uid, today, amount, 1 if rewarded else 0, now_iso()),
                )
                cleared_now = False
                clear_for_me = 0
                if new_cur >= float(row["target_value"] or 0):
                    con.execute(
                        "UPDATE party_goals SET current_value = ?, completed_at = ? WHERE id = ?",
                        (new_cur, now_iso(), gid),
                    )
                    cleared_now = True
                    parts = con.execute(
                        "SELECT DISTINCT user_id FROM party_goal_logs WHERE goal_id = ? ORDER BY user_id", (gid,)
                    ).fetchall()
                    for p in parts:
                        pid = p["user_id"]
                        ins = con.execute(
                            "INSERT OR IGNORE INTO party_goal_rewards(goal_id, user_id, bonus_xp, bonus_coins, created_at) VALUES(?,?,?,?,?)",
                            (gid, pid, PARTY_CLEAR_REWARD["xp"], PARTY_CLEAR_REWARD["coins"], now_iso()),
                        )
                        if ins.rowcount == 1:
                            if pid == uid:
                                clear_for_me = PARTY_CLEAR_REWARD["coins"]
                            else:
                                con.execute(
                                    "UPDATE users SET xp = xp + ?, coins = coins + ? WHERE user_id = ?",
                                    (PARTY_CLEAR_REWARD["xp"], PARTY_CLEAR_REWARD["coins"], pid),
                                )
                else:
                    con.execute("UPDATE party_goals SET current_value = ? WHERE id = ?", (new_cur, gid))
                total_xp = dxp + (PARTY_CLEAR_REWARD["xp"] if clear_for_me else 0)
                total_coins = dcoins + clear_for_me
                if total_xp or total_coins:
                    apply_delta(con, uid, total_xp, total_coins)
                new_xp = con.execute("SELECT xp FROM users WHERE user_id = ?", (uid,)).fetchone()["xp"]
                new_level = level_from_xp(max(0, new_xp))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(
            con, uid, today,
            party_goal_id=gid,
            delta_xp=total_xp, delta_coins=total_coins,
            rewarded=rewarded, cleared_now=cleared_now,
            clear_bonus_xp=PARTY_CLEAR_REWARD["xp"] if clear_for_me else 0,
            clear_bonus_coins=clear_for_me,
            logs_today=n_today + 1,
            rewarded_logs_left_today=max(0, PARTY_LOG_DAILY_REWARD_CAP - r_today - (1 if rewarded else 0)),
            leveled_up=bool(total_xp > 0 and new_level > old_level),
            old_level=old_level, new_level=new_level,
        )
    finally:
        con.close()


@app.post("/api/party-goals/delete")
def api_party_goal_delete():
    uid = req_user()
    if not uid:
        return err("no_user", "사용자 정보를 확인할 수 없어요. 앱에서 다시 열어 주세요.", 401)
    gid = parse_id(body_json().get("goal_id"))
    if gid is None:
        return err("bad_request", "공동 목표 정보가 올바르지 않아요.")
    today = kst_today()
    con = connect()
    try:
        try:
            with immediate(con):
                row = con.execute("SELECT * FROM party_goals WHERE id = ?", (gid,)).fetchone()
                if row is None:
                    raise ApiError("not_found", "존재하지 않는 공동 목표예요.", 404)
                con.execute("DELETE FROM party_goal_logs WHERE goal_id = ?", (gid,))
                con.execute("DELETE FROM party_goal_rewards WHERE goal_id = ?", (gid,))
                con.execute("DELETE FROM party_goals WHERE id = ?", (gid,))
        except ApiError as e:
            return err(e.code, e.message, e.status, **e.extra)
        return state_response(con, uid, today, deleted_party_goal=gid)
    finally:
        con.close()


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
    )

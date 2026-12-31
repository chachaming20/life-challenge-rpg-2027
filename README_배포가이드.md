# 🏆 2027년 인생 챌린지 RPG — 독립 웹앱(PWA) 배포 가이드

피클(Pickle) 앱 없이, **일반 웹 브라우저(iPhone Safari · Android Chrome · PC)** 에서 링크만 열면
누구나 회원가입하고 함께 쓸 수 있는 독립 웹앱입니다. 홈 화면에 추가하면 일반 앱처럼 열립니다(PWA).

| 이런 걸 할 수 있어요 | 설명 |
|---|---|
| 🎯 80개 일상 챌린지 | 물 마시기·운동·공부·절약 등 8개 카테고리 80개 + 나만의 목표 무제한 추가(최대 30개) |
| 🧒 v6.2 남/여 SD 치비 캐릭터 + 펫 8종 | 피부톤·헤어·헤어색 무료 꾸미기, 상점 69종(전설 오마주 포함) |
| 📸 인증샷 보너스 | 난이도별 +5 / +10 / +15 XP·코인 (640px·80KB 자동 압축) |
| 🏔️ 중장기 목표 3종 | 누적형 · 체중 감량 · 금주/금연 D-Day |
| 🤝 파티 협동 | 초대 코드로 친구 합류 → 초대 보너스 코인, 파티 공동 목표 레이드 |
| 🏅 실시간 지인 랭킹 | 전체 XP · 오늘 달성 · 최장 스트릭 3가지 기준 |

---

## 📁 폴더 구성

```
life-challenge-rpg-web/
├── app.py                 # Flask 서버 (게임 규칙 · 로그인 · API)
├── index.html             # 화면 전체 (HTML+CSS+JS 한 파일)
├── sw.js                  # 서비스 워커 (앱 껍데기만 오프라인 캐시)
├── static/
│   ├── manifest.json      # PWA 매니페스트 (앱 이름·아이콘·색)
│   ├── icon-192.png / icon-512.png / icon-512-maskable.png / apple-touch-icon.png
├── requirements.txt       # 필요한 파이썬 패키지 3개
├── Dockerfile             # 도커로 어디서든 실행
├── render.yaml            # Render.com 원클릭 배포 설정
├── Procfile               # Railway / Heroku 호환 시작 명령
├── .env.example           # 환경변수 예시
├── .gitignore
└── README_배포가이드.md    # 지금 보고 있는 이 문서
```

데이터는 모두 **SQLite 파일 하나(`data/challenge.db`)** 에 저장됩니다. 외부 DB가 필요 없어요.
비밀번호는 `Werkzeug(pbkdf2:sha256)` 해시로만 저장하고 평문은 절대 저장하지 않습니다.

---

## 🖥️ ① 내 컴퓨터에서 5분 만에 실행해 보기

준비물: **Python 3.10 이상** (설치되어 있지 않으면 <https://www.python.org/downloads/> 에서 설치)

### Mac / Linux (터미널)

```bash
cd life-challenge-rpg-web
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

### Windows (PowerShell)

```powershell
cd life-challenge-rpg-web
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

실행되면 브라우저에서 **<http://127.0.0.1:5000>** 을 엽니다.
처음 열면 귀여운 **로그인 / 회원가입** 화면이 나와요.
→ `회원가입` 탭 → 닉네임(아이디) + 4자 이상 비밀번호 + 👦 남자 / 👧 여자 선택 → **모험 시작!**

> **같은 와이파이의 휴대폰에서 열어 보려면**
> Windows: `set HOST=0.0.0.0 && python app.py`
> Mac/Linux: `HOST=0.0.0.0 python app.py`
> 실행 후 컴퓨터의 IP(예: `http://192.168.0.10:5000`)로 휴대폰에서 접속하세요.
> (로컬 http 주소에서는 홈 화면 추가·서비스 워커가 제한될 수 있어요. 실제 배포는 아래처럼 HTTPS로!)

### Docker로 실행 (선택)

```bash
docker build -t life-challenge-2027 .
docker run -d -p 8000:8000 -v challenge-data:/data --name challenge2027 life-challenge-2027
# → http://127.0.0.1:8000
```

---

## ☁️ ② GitHub에 올리기

Render·Railway 같은 무료 호스팅은 GitHub 저장소를 가져다 배포합니다.

1. <https://github.com> 에 로그인 → 우측 상단 **+** → **New repository**
2. 이름 예: `life-challenge-rpg` → **Public**(또는 Private) → **Create repository**
3. 저장소 화면의 **uploading an existing file** 링크를 눌러 **이 폴더 안의 파일들**을 모두 끌어다 놓고 **Commit changes**
   - 꼭 필요한 것: `app.py`, `index.html`, `sw.js`, `static/` 폴더, `requirements.txt`, `Dockerfile`, `render.yaml`, `Procfile`, `.gitignore`
   - ⚠️ `data/` 폴더(내 데이터베이스)와 `.secret_key` 는 **올리지 마세요.** (`.gitignore`가 자동으로 막아 줍니다)

> git 명령을 쓸 줄 알면:
> ```bash
> git init
> git add .
> git commit -m "2027 life challenge RPG standalone web app"
> git branch -M main
> git remote add origin https://github.com/내아이디/life-challenge-rpg.git
> git push -u origin main
> ```

---

## 🚀 ③ 무료로 배포하기 — Render.com (가장 쉬움)

### 방법 A — Blueprint 원클릭 배포

1. <https://render.com> 가입 (GitHub 계정으로 바로 로그인 가능)
2. 대시보드 → **New +** → **Blueprint**
3. ②에서 만든 GitHub 저장소 선택 → **Connect** → 저장소에 있는 `render.yaml` 을 자동으로 읽어 설정을 채워 줍니다
4. **Apply** → 몇 분 기다리면 `https://life-challenge-rpg.onrender.com` 같은 주소가 생깁니다 (실제 주소는 Render 화면에서 확인)

### 방법 B — 직접 설정 (Blueprint가 안 될 때)

**New +** → **Web Service** → 저장소 연결 후 아래처럼 입력:

| 항목 | 값 |
|---|---|
| Runtime | Python 3 |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 60 app:app` |
| Instance Type | Free |

**Environment Variables** (Advanced → Add Environment Variable):

| Key | Value |
|---|---|
| `DATA_DIR` | `/data` |
| `COOKIE_SECURE` | `1` |
| `SECRET_KEY` | (Generate 버튼으로 랜덤 생성 — 아무도 모르는 32자 이상 문자열) |
| `PYTHON_VERSION` | `3.12.6` |

---

### ⚠️ Render 무료 플랜의 솔직한 주의사항

무료 플랜은 **영구 디스크가 없고 파일 시스템이 휘발성**입니다.

1. **잠자기(sleep)**: 15분 동안 아무도 접속하지 않으면 서비스가 잠들고, 다음 접속 때 깨느라 **30~60초** 걸립니다. (친구들에게 "처음엔 좀 느릴 수 있어"라고 알려 주세요.)
2. **데이터 초기화 위험**: **재배포(Deploy) 또는 서비스 재시작 때 `/data`의 `challenge.db`가 비워집니다.** → 챌린지 기록·캐릭터·코인이 사라질 수 있어요.
   - **오래 쓰려면** Render 유료 플랜(Starter 이상)에서 `render.yaml` 맨 아래 주석을 풀고 `disk`(1GB)를 붙이세요 (`mountPath: /data`).
   - 또는 아래 **Railway + 볼륨**을 쓰면 무료 크레딧/저가로 데이터를 보존할 수 있습니다.
3. 무료 플랜 월 시간 제한이 있으니, 한 달 내내 24시간 돌리기보다 **친구들과 함께 쓰는 기간에만** 켜는 것을 추천합니다.

### 대안 — Railway (볼륨으로 데이터 보존)

1. <https://railway.app> 가입 → **New Project** → **Deploy from GitHub repo** → 저장소 선택
2. Railway가 `Procfile`을 자동으로 인식합니다 (`Start Command`가 비어 있으면 `Procfile` 내용을 넣으세요)
3. **Variables**: `DATA_DIR=/data`, `COOKIE_SECURE=1`, `SECRET_KEY`(랜덤 32자↑)
4. 서비스 → **Settings → Volumes → Add Volume** → Mount Path: `/data`
   → 이제 재배포해도 DB가 유지됩니다. (Railway는 체험 크레딧 이후 사용량 과금 — $5 정도의 Hobby 플랜)

---

## 📲 ④ 카카오톡으로 공유하고, 홈 화면에 앱처럼 추가하기

### 카카오톡 공유

- 배포 주소(예: `https://life-challenge-rpg.onrender.com`)를 카톡 채팅방에 그대로 붙여 보내면 됩니다.
- 미리보기 카드 제목·설명은 `index.html` 의 `og:title`, `og:description` 에서 나옵니다.
- **미리보기 이미지**를 카톡에도 뜨게 하려면: 배포 후 `index.html` 에서
  ```html
  <meta property="og:image" content="/static/icon-512.png">
  ```
  를 실제 주소로 한 번 바꿔 주세요(예: `content="https://life-challenge-rpg.onrender.com/static/icon-512.png"`).
  (카카오톡 서버는 페이지에 들어간 JS를 실행하지 않고 이 태그만 읽기 때문이에요.)
- **친구 초대**: 앱 안 **랭킹 탭 → 내 파티 초대 코드**의 `공유`/`링크 복사` 버튼을 쓰면
  `...?party=ABCDEF` 링크가 만들어지고, 친구가 그 링크로 들어와 회원가입하면
  **초대 코드가 자동 입력**되어 바로 합류합니다.
  - 친구 합류 시: 친구에게 **+20코인**, 초대한 사람에게 **+50코인** (친구 1명당 1회, 최대 20명)
  - 이미 가입한 친구는 **랭킹 탭의 ‘친구 초대 코드’ 칸**에 코드를 넣고 `파티 합류`를 누르면 됩니다.

### 📱 iPhone(Safari) 홈 화면에 추가
1. Safari로 배포 주소 열기
2. 하단 **공유 버튼(⬆️)** → 아래로 스크롤 → **홈 화면에 추가**
3. 이름 확인 후 **추가** → 홈 화면에 🏆 아이콘이 생기고, 누르면 주소창 없는 전체 화면 앱처럼 열립니다

### 🤖 Android(Chrome) 홈 화면에 추가
1. Chrome으로 배포 주소 열기
2. 우측 상단 **⋮ 메뉴** → **앱 설치** (또는 **홈 화면에 추가**)
3. 설치하면 앱 서랍에 아이콘이 생깁니다

### 💻 PC
- Chrome/Edge 주소창 오른쪽의 **설치(⊕)** 아이콘을 누르면 별도 앱 창으로 열립니다.

---

## 💾 ⑤ 데이터 백업 · 영구 보존 팁

- **백업 파일**: 서비스의 데이터 폴더에 있는 **`challenge.db` 파일 하나**가 전부입니다. (로컬이면 `data/challenge.db`)
  서버를 잠시 멈추고 이 파일을 복사해 두면 완벽한 백업이 됩니다. 복원은 같은 위치에 덮어쓰기만 하면 끝.
- **Render 무료**에서는 위에 적은 대로 재시작 시 데이터가 사라질 수 있으니, 꼭 유지하고 싶은 날은 기록을 캡처해 두거나 유료 디스크/Railway 볼륨을 쓰세요.
- **집 PC에서 24시간 운영**하는 방법도 있어요: 위 ①처럼 실행한 뒤 <https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/> 의 `cloudflared tunnel --url http://127.0.0.1:5000` 으로 임시 HTTPS 주소를 만들면 데이터가 내 PC에 그대로 남습니다(PC가 켜져 있어야 함).
- SQLite 파일은 백업·이동이 파일 복사 한 번이라, 친구들 기록을 옮길 때도 `challenge.db`만 옮기면 됩니다.

---

## ❓ 자주 묻는 질문

**Q. 비밀번호를 잊었어요.**
이 앱은 이메일 인증 없이 닉네임+비밀번호만으로 가입하므로 자동 재설정 메일은 없습니다. 대신 **서버 관리자(배포한 사람)** 가 서버에서 비밀번호를 다시 정해 줄 수 있습니다. 서버 폴더에서:

```bash
DATA_DIR=./data python3 -c "
import sqlite3, os
from werkzeug.security import generate_password_hash
db = os.path.join(os.environ.get('DATA_DIR', './data'), 'challenge.db')
nick = input('닉네임(아이디): ').strip().lower()
pw = input('새 비밀번호(4자 이상): ').strip()
con = sqlite3.connect(db)
con.execute('UPDATE users SET password_hash = ? WHERE login_id = ?', (generate_password_hash(pw, method='pbkdf2:sha256'), nick))
con.commit(); print('변경 완료:', con.total_changes)
"
```

(배포된 서버에서는 Render/Railway의 Shell 또는 로컬에서 DB를 내려받아 실행하세요.)

**Q. 닉네임을 바꾸면 로그인도 바뀌나요?**
아니요. 로그인 아이디는 **가입할 때 정한 닉네임** 그대로입니다. 프로필에서 바꾸는 닉네임은 랭킹·화면에 보이는 이름만 바뀝니다.

**Q. 친구가 내 기록을 볼 수 있나요?**
랭킹에 레벨·XP·오늘 달성 수·연속 달성·인증샷 개수·캐릭터 모습만 보입니다. 인증샷 사진 원본과 목표 내용은 본인만 볼 수 있어요.

**Q. 여러 명이 동시에 써도 되나요?**
네. SQLite 락 타임아웃(8초)과 worker 1개+스레드 8개 설정으로 친구 수십 명 규모까지 충분합니다.

**Q. 서버를 재시작해도 로그인이 유지되나요?**
`SECRET_KEY`가 그대로면(환경변수로 고정하거나 `DATA_DIR/.secret_key` 파일이 남아 있으면) 30일 동안 로그인이 유지됩니다. 무료 호스팅에서 파일이 초기화되면 다시 로그인하면 됩니다.

**Q. 앱을 업데이트하려면?**
`index.html`·`app.py`를 고쳐서 GitHub에 다시 올리면 호스팅이 자동으로 재배포합니다. 서비스 워커 캐시는 `sw.js` 맨 위 `CACHE = 'life-challenge-2027-shell-v2.0.0'`의 버전을 올려 주면 휴대폰에서도 새 화면으로 바로 바뀝니다.

---

## 🔐 보안 요약 (운영자용)

- 비밀번호: `pbkdf2:sha256` 해시 저장(평문 저장 없음), 4자 이상
- 세션: 서명된 쿠키 `HttpOnly`, `SameSite=Lax`, 30일 만료, HTTPS 배포 시 `Secure`(`COOKIE_SECURE=1`)
- 로그인 시도 제한: 같은 IP·아이디로 10분에 8회 실패하면 429로 잠시 차단
- 미로그인 상태에서 `/api/load`·`/api/me`·모든 변경 API 호출 시 `401` JSON 반환
- 개인 데이터 API 응답은 `Cache-Control: no-store`, 서비스 워커는 `/api/*` 를 절대 캐시하지 않음
- 인증샷은 본인 것만 조회 가능, 이미지 파일(JPEG/PNG/WEBP) 매직 바이트 검증 + 80KB 제한

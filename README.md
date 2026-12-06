# PlantCare Optimizer

식물 환경 분석 및 물주기 최적화 프로그램

여러 식물의 물주기 상태를 관리하고, 환경 데이터(온도·습도·햇빛)를 바탕으로 7일간의 토양 수분 변화를 시뮬레이션하여 **완전 탐색 알고리즘**으로 최적의 물주기 계획을 계산하는 Streamlit 웹 애플리케이션입니다.

---

## 데모영상
<https://youtu.be/Mg3Uxw0hEeM?si=4bVzp5BhZxyj_wGF>

### 따라해 보기
1. **My Plants** → "기본값 불러오기"에서 `Monstera (몬스테라)` 선택(영상에서는 선인장) → **식물 추가**
2. **Analysis & Optimization** → 환경 데이터 분석 → "CSV로 가져오기"에서 `data/sample_data.csv` 업로드 → **가져오기** (day 1 날짜는 기본값 그대로)
3. **Dashboard**로 이동 → 수분이 낮아진 식물이 "💧 Water needed"로 맨 위에 표시됨 → 공급량 입력 후 **물 줬어요 (기록하기)**
4. **Watering**에서 방금 기록한 급수 이력 확인
5. **Analysis & Optimization** → 수분 예측 · 최적화 탭 → **최적 물주기 계획 계산하기** → 7일 계획과 그래프 확인
6. 프로그램을 종료했다가 다시 실행해도 식물과 기록이 그대로 남아 있음 (SQLite, 이건 영상에 안 나옴)

---

## 실행 방법

### 1. 준비물
- Python 3.9 이상
- 별도의 데이터베이스 서버 설치 **불필요** (SQLite는 Python에 내장되어 있습니다)

### 2. 패키지 설치
프로젝트 폴더에서 터미널(명령 프롬프트)을 열고 실행합니다.

```
py -m pip install -r requirements.txt
```

### 3. 프로그램 실행
```
py -m streamlit run main.py
```
잠시 후 브라우저가 자동으로 열립니다. 열리지 않으면 터미널에 표시된 주소(보통 `http://localhost:8501`)를 브라우저에 입력하세요.

처음 실행하면 같은 폴더에 `plantcare.db` 파일이 자동으로 생성되며, 프로그램을 종료해도 식물 정보와 기록이 유지됩니다.

---

## 주요 기능

### 식물 관리 (My Plants)
- 식물 추가 / 수정 / 삭제
- 식물별 적정 토양 수분 범위 설정
- 식물별 선호 주변 습도 범위 설정
- 물주기 방식 설정 (소량 자주 / 표준 / 듬뿍 가끔)
- 몬스테라, 스투키, 금전수 기본값 불러오기

### 물주기 관리 (Dashboard, Watering)
- **Dashboard**: 오늘 물을 줘야 하는 식물을 맨 위에 표시
- 물주기 상태 자동 판단: Water needed / No watering needed / No data (수분이 적정 최소값 미만이거나 곧 마를 때 Water needed, 과습이면 함께 표시)
- 물주기 완료 체크 및 실제 공급량(ml) 입력
- 날짜별 급수 이력 저장 및 조회

### 분석 및 최적화 (Analysis & Optimization)
- 환경 데이터 기록 추가 및 CSV 가져오기
- 기초 통계, 변수 간 상관관계 분석, 토양 수분 기록 그래프
- 7일간 토양 수분 변화 예측
- 완전 탐색 알고리즘으로 최적 물주기 계획 계산
- 적정 수분 범위와 날짜별 급수량 그래프 표시

---

## 화면 구성

| 메뉴 | 설명 |
|---|---|
| Dashboard | 전체 식물 상태 및 오늘의 물주기 목록 |
| My Plants | 식물 추가, 삭제, 개별 설정 |
| Watering | 물주기 체크 및 급수 이력 |
| Analysis & Optimization | 환경 분석, 수분 예측, 최적화 결과 |

---

## 데이터베이스 구조

로그인 기능이 없는 **로컬 단일 사용자용** SQLite 데이터베이스(`plantcare.db`)를 사용합니다. 세 테이블은 식물 ID(`plant_id`)로 연결됩니다.

| 테이블 | 저장 정보 |
|---|---|
| `plants` | 식물 이름, 물주기 방식, 수분 범위, 습도 범위, 시뮬레이션 계수 |
| `watering_logs` | 식물 ID, 날짜, 실제 물 공급량(ml), 완료 여부 |
| `environment_logs` | 식물 ID, 날짜, 온도, 주변 습도, 햇빛, 토양 수분 |

식물을 삭제하면 해당 식물의 급수 기록과 환경 기록도 함께 삭제됩니다.

---

## 알고리즘 설명

1. **수분 감소 모델**: 온도, 공기 습도, 햇빛 세기와 식물별 건조 계수로 하루 토양 수분 감소량을 계산합니다.
2. **급수 반영**: 급수량(ml) × 식물별 급수 효율만큼 수분이 증가합니다 (최대 100%).
3. **현재 수분 추정**: 마지막 측정값에서 오늘까지 매일의 수분 감소와 완료된 급수 기록을 반영해 현재 수분을 추정하고, 적정 범위와 비교해 물주기 상태를 판단합니다.
4. **완전 탐색 최적화**: 식물의 물주기 방식이 정한 하루 급수량 후보 3가지(예: 0 / 50 / 100 ml)로 7일간의 모든 조합 **3⁷ = 2,187개**를 시뮬레이션합니다.
5. **비용 함수**: 아래 항목에 패널티를 주고, 비용이 가장 낮은 계획을 선택합니다.
   - 수분 부족 (적정 최소값 미만)
   - 과습 (적정 최대값 초과)
   - 총 물 사용량
   - 물주기 횟수

| 물주기 방식 | 하루 급수량 후보 |
|---|---|
| 소량 자주 | 0 / 30 / 60 ml |
| 표준 | 0 / 50 / 100 ml |
| 듬뿍 가끔 | 0 / 100 / 200 ml |

---

## CSV 가져오기

Analysis & Optimization → 환경 데이터 분석 → "CSV로 가져오기"에서 환경 기록을 한 번에 불러올 수 있습니다. `data/sample_data.csv` 등 3개의 샘플 파일이 포함되어 있습니다.

```csv
day,temperature,humidity,sunlight,moisture
1,23,55,5,65
2,25,50,7,59
...
```

- 필수 열: `temperature`, `humidity`, `moisture`, 그리고 `date` 또는 `day`
- 선택 열: `sunlight` (없으면 5로 처리)
- `day` 열을 쓰는 경우, day 1에 해당하는 날짜를 화면에서 선택합니다.

---

## 파일 구성 

```
PlantCare-Optimizer/
├── main.py              # 프로그램 전체 (UI, DB, 시뮬레이션, 최적화)
├── requirements.txt     # 필요한 패키지 목록
├── README.md
├── LICENSE              # MIT License
├── plantcare.db         # SQLite 데이터베이스 (없으면 첫 실행 시 자동 생성)
├── data/                # 예시 환경 데이터 (CSV 가져오기용)
│   ├── sample_data.csv
│   ├── sample_rose.csv
│   └── sample_cactus.csv
├── .streamlit/
│   └── config.toml      # 앱 테마(색상) 설정
└── .vscode/
    └── settings.json    # VS Code 편집기 설정 (프로그램 실행과 무관)
```

## 사용 기술

Python · Streamlit · SQLite · pandas · NumPy · Matplotlib

## 한계 및 개선 방향

- 모든 식물에 동일한 단순 수분 모델을 쓰며, 계수는 실제 데이터로 검증·보정되지 않았습니다.
- 7일 예측 시 환경(온도·습도·햇빛)이 일정하다고 가정합니다. 날씨 예보 데이터 연동으로 개선할 수 있습니다.
- 로그인 기능이 없는 단일 사용자용 구조입니다.

## 참고자료 / References

- 토양 수분 감소 모델, 식물별 계수, 비용 함수, 물주기 상태 판단 기준은 이 프로젝트에서 직접 설계한 단순 모델이며, 별도의 오픈소스 코드를 복사해 사용하지 않았습니다. 식물별 수치는 검증되지 않은 가정값입니다.
- 사용한 라이브러리와 공식 문서
  - [Streamlit](https://docs.streamlit.io/) — 웹 UI
  - [pandas](https://pandas.pydata.org/), [NumPy](https://numpy.org/) — 데이터 처리
  - [Matplotlib](https://matplotlib.org/) — 그래프
  - [SQLite / Python `sqlite3`](https://docs.python.org/3/library/sqlite3.html) — 데이터베이스
- 개발 과정에서 AI 도구(Claude, Anthropic)의 도움을 받아 코드 작성·수정 및 문서 초안 작성을 했습니다.

## 라이선스

이 프로젝트는 [MIT License](LICENSE)로 공개됩니다.

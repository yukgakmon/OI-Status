# OI Status

> **파일은 현재를 보여주고, 기록은 지나온 과정을 보여준다.**

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

OI Status는 개인의 공부·창작·개발 프로젝트에서 생기는 자료와 변화의 흔적을 모아, 별도로 일지를 작성하지 않아도 작업 과정을 남기고 다시 활용할 수 있게 하는 **Windows용 로컬 기록·프로젝트 관리 프로토타입**입니다.

*An open-source, local-first Windows desktop prototype for capturing file changes, organizing personal knowledge with PARA, and reusing project history.*

## 1. 해결하려는 문제

개인의 활동은 여러 폴더와 프로그램에 흩어져 있습니다. 결과물은 남아도 왜 만들었고 무엇을 바꿨는지 별도로 기록하는 일은 미루기 쉽습니다. 또한 파일에 `v1`, `v2`, `최종`, `진짜최종`을 붙여 저장하면 원본을 찾고 비교하는 일도 어려워집니다.

OI Status는 기록을 별도의 숙제로 만들지 않고, **평소의 작업 과정에서 기록을 생성하고 정리하는 경험**을 제공합니다. 사용자 파일의 원본과 변화는 로컬 Git 저장소에 보존하며, PARA(Project·Area·Resource·Archive)를 기반으로 관련 자료를 연결합니다. AI는 필요하고 사용자가 동의한 상황에서만 정리와 질의를 지원합니다.

## 2. 주요 기능

| 기능 | 설명 |
|---|---|
| 첫 자료 수집 | 사용자가 허용한 폴더를 검사하고 원본 버전을 로컬 Library에 저장합니다. 중단된 첫 수집은 재개할 수 있습니다. |
| PARA 정리 · 탐색 | 자료를 프로젝트, 지속 영역, 참고 지식, 보관 영역에 연결하고 그래프 또는 트리로 탐색합니다. |
| 프로젝트 작업 공간 | 시작 이유, 하위 프로젝트, 할 일, 작업·참고자료·공유 폴더, 파일 생성 및 가져오기를 관리합니다. |
| 자동 기록 · Supporter | Windows 시작 시 수집(선택), 버튼 또는 단축키로 파일 변화 체크포인트를 만들 수 있습니다. AI 판단과 사용자 답변을 구분하여 기록합니다. |
| 분기 가능한 파일 이력 | 하나의 작업 파일로 과거의 기록을 비교하고 원하는 시점부터 이어갈 수 있습니다. 과거에서 변경을 기록하면 별도의 가지가 생기며 기존 기록은 보존됩니다. |
| 공유용 자료 만들기 | 대화로 자료 목록을 구성하고 동일한 공유 폴더를 갱신합니다. 이전 구성과 파일은 내부 이력에 보존하여 필요할 때 내보낼 수 있습니다. |
| 자료 찾기 · Codex 연결 | 사용자가 연결에 동의하면 Codex CLI와 프로젝트별 MCP·작업 지침을 통해 기록, 참조 자료, TODO를 조회하고 지원 요청을 전달할 수 있습니다. |

### 핵심 시연: 파일은 하나, 변화 이력은 여러 가지

아래는 개인정보가 포함되지 않은 별도 시연 프로젝트의 **실제 프로토타입 화면**입니다.

![File history showing original and branched versions](docs/screenshots/file-history.png)

기본 흐름 v1 → v2 → v3 → v4에서 v2로 돌아간 다음 작업하면 v3-1 → v4-1이라는 가지가 생성됩니다. 실제 작업 파일은 하나이고, 원하는 시점을 선택해 전환할 수 있습니다. 현재 파일에 기록하지 않은 수정이 있으면 전환 전에 보호합니다.

![Side-by-side comparison of recorded versions](docs/screenshots/version-compare.png)

두 기록을 나란히 비교합니다. 텍스트의 경우 앱에서 비교하고, 다른 파일 형식은 비교용 임시 사본을 기존 프로그램으로 엽니다. 이전 버전은 원하는 경우에만 별도 파일로 내보냅니다.

## 3. 실행 환경 및 설치

- Windows 10/11 (개발 및 검증 환경: Windows, Python 3.13)
- Python **3.11 이상** (권장: 검증한 Python 3.13)
- [Git](https://git-scm.com/downloads) 설치 및 `git` 명령 실행 가능
- AI 연동 기능을 이용하는 경우에만 [OpenAI Codex CLI](https://developers.openai.com/codex/cli/) 및 사용자 로그인 필요
- 로컬 기본 기능과 아래 데모는 AI 계정·API 키 없이 실행할 수 있습니다.

PowerShell에서 실행:

```powershell
git clone https://github.com/yukgakmon/OI-Status.git
cd OI-Status
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
```

### 바로 시연 (권장)

```powershell
.\.venv\Scripts\python.exe tools/demo_file_history.py
```

개인 폴더를 수집하지 않고 독립된 임시 Library와 가상 작업 파일을 만든 뒤 분기된 변화 이력 화면을 엽니다. 최초 시연은 Git 캡처를 몇 차례 실행하므로 잠시 기다려 주세요. 비교할 버전을 선택해 **버전 비교**, **이 시점부터 작업하기**, **이전 버전 별도 저장**을 시험할 수 있습니다.

### 새 시험용 Library로 실행

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
.\.venv\Scripts\python.exe -m oi_status_pc --fresh-test
```

일반 사용은 `--fresh-test`를 제외하고 실행합니다. 첫 실행에서는 보관함과 작업 공간, 수집할 폴더, 선택적인 AI 사용 여부를 설정합니다. 시험할 때는 반드시 별도의 작은 샘플 폴더를 선택하는 것을 권장합니다.

## 4. 사용 흐름

1. **설정과 수집**: Library와 PARA 작업 공간을 지정하고 수집 범위에 동의합니다. 기존 파일은 수집 직후 임의 이동하지 않습니다.
2. **프로젝트 시작**: 필요한 작업 환경 및 작업물을 준비하고, 기존 프로젝트의 재사용할 Resource를 연결합니다.
3. **일상적인 작업**: 기존 프로그램에서 그대로 작업합니다. `Ctrl+Shift+R` 또는 기록 버튼으로 변경을 캡처하고, 선택한 경우 AI 정리를 진행합니다.
4. **기록 보완**: Supporter 질문에 필요할 때만 답변해 자동 기록에 판단 이유 등을 추가합니다.
5. **재활용**: 변화 이력에서 이전 버전 비교·전환, 자료 찾기, 공유 폴더 갱신 등을 실행합니다.

## 5. 구현 구조

```mermaid
flowchart LR
    A[User-selected files] --> B[Capture / resume]
    B --> C[Private Git Library]
    B --> D[SQLite metadata and version graph]
    C --> E[Project and PARA]
    D --> E
    D --> F[File history / branching]
    E --> G[Resource / Supporter / share rooms]
    C --> H[Scoped MCP]
    D --> H
    H --> I[Optional Codex CLI]
    I --> J[Validated requests]
    J --> D
```

- **Python / PySide6**: Windows 데스크톱 UI, 프로젝트 공간 및 이력 화면
- **Git**: 사용자 파일의 캡처된 원본 버전 보존. 전체 저장소를 전환하지 않고 파일 단위로 과거 원본을 복원
- **SQLite**: 버전 관계, 작업물 현재 위치, PARA 연결, 프로젝트 정보, 수집 상태, 공유 변경 이력
- **MCP / Codex CLI**: 동의된 범위의 증거 조회와 AI 제안, 프로젝트 요청 큐 처리
- **python-pptx / python-docx / openpyxl**: Office 형식 자료 처리 및 기본 파일 생성
- **pypdfium2 / Pillow**: PDF 및 이미지 증거 조회

```text
src/oi_status_pc/       애플리케이션 소스코드
schema/                SQLite 마이그레이션
src/oi_status_login.pyw Windows 로그인 시 실행 지원
docs/prompts/v1/        AI 기록 및 정리 지침
docs/screenshots/       실제 가상 자료 시연 이미지
tools/                 독립 시연 및 입력 정책 시험 도구
tests/                 합성 데이터 기반 자동 검증
```

## 6. 테스트

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$env:QT_QPA_PLATFORM = 'offscreen'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

**제출 공개본 검증 결과 (2026-12-06): 자동 테스트 131개 통과, 독립 데모에서 6개의 버전과 현재 v4-1 확인.**

테스트는 임시 Library와 합성 데이터로 실행합니다. 첫 수집 재개, 원본 해시 보존, 기존 DB 마이그레이션, 대량 PARA 그래프, 사용자 맥락 기록, 공유 이력, 분기형 파일 전환, 실제 PPTX 복원과 로컬 MCP 통신을 검증합니다. 개인 자료, 고객 인터뷰 데이터, 내부 개발 기록 및 해당 자료에 의존하는 연구 실험은 이 공개 저장소에 포함하지 않습니다. 공개된 테스트는 독립적으로 실행됩니다.

## 개발 과정 (Git history)

### 주요 개발 단계 한눈에 보기

전체 커밋을 읽지 않아도 개발 과정과 기술적 개선을 확인할 수 있도록 대표 커밋을 정리했습니다. 각 단계는 실제 개발 과정에서 일부 병행되었습니다.

| 단계 | 주요 개발 내용 및 해결한 문제 | 대표 커밋 |
|---|---|---|
| 1. 기록 기반 구축 | Git으로 파일의 원본과 변화 보존, 중단된 첫 수집 재개 | [로컬 Library 구축](https://github.com/yukgakmon/OI-Status/commit/ef7bfc1b551fc95a9d3ccaad582f33471a1daee2) · [수집 재개](https://github.com/yukgakmon/OI-Status/commit/03450a9387f66d28a23a2eda40d0812ac6773990) |
| 2. PARA 자동 정리 | AI가 자료의 소속을 판단하고 사용자가 배치를 검토하도록 연결 | [첫 수집과 PARA 연결](https://github.com/yukgakmon/OI-Status/commit/1ba49a0c3a3d83ef79720170410437405d84de6f) |
| 3. 대량 자료 처리 최적화 | 모든 파일의 본문을 읽는 대신 필요한 증거를 선별해 AI 입력량을 절감 | [증거 조회량 제어](https://github.com/yukgakmon/OI-Status/commit/50b7dd6c6) |
| 4. 자료 찾기와 그래프 | 관련 자료를 대화로 검색하고 대규모 Library의 그래프·트리를 탐색 | [대화형 자료 찾기](https://github.com/yukgakmon/OI-Status/commit/8269db515) · [그래프 배치 개선](https://github.com/yukgakmon/OI-Status/commit/cbb027b5a4804a59752bd1370323c4b1a982747f) |
| 5. 프로젝트 작업 공간과 Supporter | 작업을 이어가는 공간을 구성하고, 자동 기록에서 부족한 판단 이유만 질문해 보완 | [작업 공간 개선](https://github.com/yukgakmon/OI-Status/commit/86e2f94c90ced3a624c671658c144f1739ee9151) · [질문 선별과 기록 보완](https://github.com/yukgakmon/OI-Status/commit/90f463157806f3ccd25310509db45ebbcacff37f) |
| 6. 경험의 재활용 | Resource를 출처가 있는 개인 위키로 연결하고, 기존 경험과 자료를 다음 프로젝트에 활용하는 기반 마련 | [Resource 위키](https://github.com/yukgakmon/OI-Status/commit/b9b5c2afbcbd997f2f8e20ee0abaaea8ed1d7d2e) · [프로젝트 흐름 검증](https://github.com/yukgakmon/OI-Status/commit/3f8e48e09085be1d5a2eb67b897b0940fda816ba) |
| 7. 파일과 공유 이력 | 버전마다 파일이나 공유 폴더를 복제하는 대신 하나의 작업물에서 비교·복원·분기를 지원 | [공유 폴더 이력](https://github.com/yukgakmon/OI-Status/commit/4eb646af0) · [파일별 분기 및 안전한 전환](https://github.com/yukgakmon/OI-Status/commit/03004c18f1a4b0bb57025cd7dacefa3b8b32e29b) |

### 대표 기술 개선: 첫 정리의 AI 사용량

약 25,000개 파일을 수집한 실제 개발 환경에서 초기 방식의 소규모 측정값을 전체 자료에 단순 환산하니, 당시 사용 계정의 5시간 AI 사용량 한도를 약 **2,300%** 사용할 것으로 추정되었습니다. 이를 해결하기 위해 폴더·프로젝트 단위 분류와 필요한 증거만 조회하는 방식을 적용했습니다. 최종 개선 후 같은 규모의 정리를 실행했을 때 사용자가 관찰한 한도 소모량은 약 **50%**였습니다.

초기 값은 일부 실행을 바탕으로 한 추정치이고 최종 값은 당시 계정 화면에서 관찰한 근삿값입니다. 동일 조건의 통제된 벤치마크나 모든 사용 환경에 대한 보장 수치는 아닙니다. 핵심은 대량 첫 정리에서 AI가 읽어야 하는 자료를 줄이는 방향으로 구조를 개선했다는 점입니다.

- [실제 개발 이력 211개 커밋 보기](https://github.com/yukgakmon/OI-Status/commits/codex/development-history/)
- [공개 제출본의 전체 Git 로그](https://github.com/yukgakmon/OI-Status/commits/main/)

초기 기획부터 PC 프로토타입, Git 원본 수집과 복구, MCP 및 PARA, 프로젝트 작업 공간, 공유 이력, 파일별 분기에 이르기까지 작성된 **실제 개발 커밋 211개**를 공개용 이력으로 재구성했습니다. 94개 커밋은 공개 소스 파일 변경을 포함하며, 117개 커밋은 기획·조사 등 비공개 파일을 제외한 후에도 실제 제목·작성 시각을 유지한 개발 체크포인트입니다.

개인 자료, 내부 조사·과제 원본 및 비공개 테스트 데이터를 제외하기 위해 원본 저장소 그대로가 아닌 소스 이력만 추출했습니다. 원래 커밋 식별자는 각 공개용 커밋 메시지에 남겼으며, 파일 집합 및 공개 작성자 이메일이 달라 공개용 커밋 SHA는 다릅니다. 현재 실행·제출용 코드는 `main`에 있습니다. 과거 시점의 코드는 당시 개발 상태이므로 실행을 보장하지 않습니다. 공개 이력을 main의 부모로도 연결해 Git 로그에서 확인할 수 있습니다.

## 7. 현재 범위 및 한계

현재 버전은 학기 텀프로젝트용 PC 프로토타입입니다. [초기 제안서](Term_Project_Proposal_OI_Status_2026-10-24.md)는 개발 시작 시점의 자료이며, 구현 범위는 이 README를 기준으로 합니다. 모바일 앱, 기기 간 자동 동기화, 상용 배포/광고, Status 및 기록 기반 부가 서비스는 이번 공개본의 완성 기능이 아닙니다. AI 분류 품질, 웹 스크랩의 브라우저별 동작은 사용 환경에 따라 차이가 날 수 있으며, Office 파일의 내용별 시각 diff는 현재 임시 사본 비교로 대체합니다. 파일 전체의 자동 정리에는 시간이 필요하므로 소규모 폴더로 먼저 시험하세요.

**개인정보:** 기본 저장소는 사용자의 로컬 PC에 있으며 수집은 사용자가 선택한 범위에서 진행합니다. Codex 기능을 사용하면 사용자가 동의한 범위의 자료가 외부 AI 서비스에 전달될 수 있습니다. AI를 사용하지 않는 설정으로도 로컬 기능을 시험할 수 있습니다.

## 8. 참고 자료 및 사용한 오픈소스

### 설계 및 기술 참고

- Tiago Forte, [The PARA Method](https://www.simonandschuster.net/books/The-PARA-Method/Tiago-Forte/9781668045565): 개인 자료 분류 체계의 개념 참고
- [Git 공식 문서](https://git-scm.com/doc): 버전 저장과 Git 명령의 사용
- [SQLite 공식 문서](https://sqlite.org/docs.html): 관계형 저장소와 마이그레이션
- [OpenAI Codex CLI](https://developers.openai.com/codex/cli/): 선택적 AI 연결 및 작업 지원
- [Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk): 로컬 MCP 프로토콜 구현

### 외부 라이브러리

| 라이브러리 | 공식 프로젝트 |
|---|---|
| PySide6 / Qt for Python | [Qt for Python](https://doc.qt.io/qtforpython-6/) · [라이선스](https://doc.qt.io/qtforpython-6/licenses.html) |
| python-pptx | [GitHub](https://github.com/scanny/python-pptx) |
| python-docx | [GitHub](https://github.com/python-openxml/python-docx) |
| openpyxl | [공식 문서](https://openpyxl.readthedocs.io/) |
| mcp | [GitHub](https://github.com/modelcontextprotocol/python-sdk) |
| pypdfium2 | [GitHub](https://github.com/pypdfium2-team/pypdfium2) |
| Pillow | [GitHub](https://github.com/python-pillow/Pillow) |

위 프로젝트들은 외부 의존성 또는 개념·API 참고로 활용했으며, 해당 라이브러리의 소스 자체를 본 프로젝트의 자체 구현으로 주장하지 않습니다. 개발 과정에는 Codex를 활용한 코드 작성 및 검증이 포함되었습니다.

## 9. 라이선스

이 프로젝트의 공개 애플리케이션 소스 및 관련 프로그램 리소스는 **GNU General Public License v3.0 only (GPL-3.0-only)** 에 따라 배포합니다. 전문은 [LICENSE](LICENSE)에 포함되어 있습니다. 외부 의존성과 참고 자료는 각각의 라이선스 및 권리 조건을 따릅니다.

이 소프트웨어는 보증 없이 제공됩니다. 오류나 개선 의견은 GitHub Issues에 남겨 주세요.

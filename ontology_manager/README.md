# Cloudera Ontology Manager

**한국어** | [English](README.en.md)

데이터 적재 → 온톨로지 자동 생성 또는 온톨로지 구성 → 권한 설정 → 온톨로지 그래프를 한 화면에서 이어서 하는 CAI Application 입니다 (Flask + HTML/CSS/JS).

화면을 보며 따라가려면 [첫 README](../README.md) 를 보세요.

| 메뉴 | 하는 일 |
|---|---|
| 데이터 적재 | HDFS/Ozone 폴더에 데이터와 DDL 을 올리고 Impala Iceberg v2 테이블을 만듭니다 (일괄 / 단건) |
| 온톨로지 자동 생성 | 업무지시서나 용어집 없이 테이블 구조(원하면 데이터 몇 행)만 보고 분류, 태그, 용어, 관계, 권한을 제안합니다. 확인하고 적용하는 방법은 온톨로지 구성과 같습니다 |
| 온톨로지 구성 | 업무지시서와 정의서(docx, xlsx, md, txt)를 테이블·컬럼과 매핑해 Atlas 분류(태그), 용어, 테이블 관계를 제안하고, 확인한 것만 적용합니다 |
| 권한 설정 | 적용한 태그로 Ranger 태그 정책(조회 허용 / 차단 / 마스킹)을 만듭니다 |
| 온톨로지 그래프 | Atlas 에서 읽은 테이블을 관계와 리니지로 이어 보여 줍니다. 테이블을 누르면 컬럼, 태그, 용어, Ranger 정책, 리니지가 나옵니다. 관계를 등록·해제할 수 있습니다 |
| 관리 | 기본 설정: 연결 상태 확인, 기본 연결과 DB, LLM 토큰. 고급 설정: Impala, 스토리지(HDFS·Ozone), 문서 검색, 온톨로지(Atlas·Ranger), LLM, 작업 |

## 화면 언어

기본은 브라우저 언어를 따릅니다. 한국어면 한국어로, 그 밖에는 영어로 보입니다. 오른쪽 위 화면 설정 메뉴에서 브라우저 / 한국어 / English 중에 고를 수 있고, 고른 값은 이 브라우저에 저장됩니다. 주소 끝에 `?lang=ko` 또는 `?lang=en` 을 붙이면 그 언어가 가장 먼저 적용됩니다.

- 화면 문구는 `static/en.js`, 서버 메시지는 `messages_en.json` 에 한국어 문장을 키로 하는 영어 문장이 있습니다. 새 문구는 `T('문장')`(화면) 이나 `tr("문장")`(서버) 로 쓰고 두 파일에 영어를 더하세요. 빠진 문장은 `tests/test_i18n.py` 가 찾습니다.
- LLM 이 만드는 태그 설명과 이미지 설명도 화면 언어로 씁니다. 이미 저장된 작업, 용어, 문서 등급 이름 같은 자료는 번역하지 않습니다.

## Atlas·Ranger 인증 방식 (관리 > 고급 설정 > 온톨로지)

- **Kerberos** (기본): 앱을 배포한 사람의 티켓으로 직접 접속합니다. Knox 가 필요 없습니다. `ADMIN_USERS` 에 적힌 사람만 쓸 수 있고, 감사 로그에는 배포자로 남습니다.
- **아이디와 비밀번호**: 각자 자기 계정으로 직접 접속합니다. 비밀번호는 최대 8시간 동안 메모리에만 둡니다.
- **Knox 토큰**: Knox 를 거치는 주소일 때 씁니다.

## Excel 표를 바로 읽는 규칙

제목 줄에 아래 이름이 있으면 LLM 없이 그대로 옮깁니다. 그 밖의 시트는 글로 보고 LLM 이 읽습니다.
용어집(`용어`, `정의`) / 태그 매핑(`테이블`, `컬럼`, `태그`) / 권한 정의(`태그`, `권한`, `대상`, `마스킹방식`) / 관계(`테이블`, `컬럼`, `참조테이블`, `참조컬럼`, `관계명`)

## 테이블 관계

관계는 Atlas 컬럼에 `JOIN_KEY` 분류(속성 `refTable`, `refColumn`, `relationName`)로 저장합니다. 이름은 관리에서 바꿀 수 있고, 다른 분류라도 `refTable`, `refColumn` 속성이 있으면 그래프에 나옵니다. 한 번에 최대 150개 테이블을 그립니다.

적재한 원본 파일(HDFS·Ozone)은 Atlas 에 `Process`(이름에 `.om_load.`)로 남기고 그래프에 점선 상자로 보여 줍니다. 전에 적재한 테이블은 온톨로지 그래프 > 관계 연결 > 원본 파일에서 연결합니다.

## 배포

1. `ontology_manager/` 를 프로젝트 루트에 둡니다.
2. New Application: Script `ontology_manager/run.py`, PBJ Workbench Python 3.10 이상, 2 vCPU / 4 GiB, 비로그인 접근 끔.
3. 환경변수: `IMPALA_CONNECTION_NAME`, `ADMIN_USERS`(쉼표 구분). 나머지는 관리 화면에서 넣을 수 있습니다.

## 권한

- **적재와 연결 설정**: 앱을 배포한 사람의 Kerberos 권한으로 실행되므로 `ADMIN_USERS` 와 프로젝트 소유자만 할 수 있습니다.
  둘 다 확인되지 않으면 앱을 열 수 있는 모두가 할 수 있으니 `ADMIN_USERS` 를 꼭 설정하세요.
- **Atlas 와 Ranger**: 위의 인증 방식을 따릅니다. 토큰과 비밀번호는 파일에 저장하지 않습니다.
- 마스킹은 Cloudera 가 지원하는 8가지(Redact, 앞/뒤 4자리, Hash, Nullify, 연도만, Unmasked, Custom)를 모두 쓸 수 있습니다. Custom 은 `{col}` 이 들어간 SQL 식이며, 관리자는 적용하기 전에 예시 값으로 시험할 수 있습니다. Unmasked 는 정책 맨 위에 넣습니다. Redact 와 앞/뒤 4자리는 Impala 에서 한글을 가리지 않으므로(4.5 에서 확인), 한글 값에는 Hash, Nullify, Custom 을 쓰세요.
- Ranger 정책을 만들려면 그 사용자에게 태그 서비스(`cm_tag`)의 정책 관리 권한이 있어야 합니다.
- Ranger 는 차단이 허용보다 우선합니다. 모든 사용자(`public`)를 차단하는 기존 정책에 허용을 더하면, 앱이 그 대상을 차단 예외(Exclude from Deny Conditions)에도 넣습니다. 차단에 본인이나 본인의 그룹, 역할이 걸리면 적용하기 전에 알리고 확인을 받습니다.

## 환경변수 (선택)

`ATLAS_URL` `RANGER_URL` `ATLAS_RANGER_AUTH`(kerberos, basic, knox) `RANGER_HIVE_SERVICE` `ATLAS_RELATION_TAG` `RANGER_TAG_SERVICE` `ATLAS_GLOSSARY` `KNOX_GATEWAY_URL` `KNOX_SSO_PATH` `KNOX_TOKEN_PATH` `CA_BUNDLE`
`LLM_BASE_URL` `LLM_MODEL` `LLM_AUTH`(cdp, token) `CDP_ENDPOINT_URL` `CDP_ACCESS_KEY_ID` `CDP_PRIVATE_KEY` `LLM_API_KEY` `ALLOWED_DATABASES` `ALLOWED_HDFS_PATHS`
`ALLOWED_OZONE_PATHS` `OZONE_SERVICE_ID` `LOCK_SETTINGS=1`(설정 변경 잠금) `MAX_UPLOAD_MB`(기본 2048)

설정과 작업 기록은 `~/.ontology_manager/` 에 저장됩니다.

## 테스트

`pip install pytest && python -m pytest tests`. 가짜 HDFS, Impala, Atlas, Ranger, LLM 을 쓰므로 실제 클러스터의 권한과 API 버전 차이는 확인하지 못합니다.

## 문서 적재와 문서 단위 권한

PDF, Word, PowerPoint, 한글(HWPX), TXT, MD 의 글과 이미지, 그리고 이미지 파일(PNG, JPG 등)을 OpenSearch(Cloudera Semantic Search)에 임베딩과 함께 저장하고, 문서마다 볼 수 있는 Ranger 역할을 붙입니다. 앱 관리자(ADMIN_USERS, 프로젝트 소유자)만 씁니다.

- 준비: 관리 > 고급 설정 > 문서 검색 에서 OpenSearch 와 임베딩 엔드포인트를 연결하고, 권한 설정 > 문서 권한 에서 등급별 역할을 정합니다.
- 인증서: 다른 클러스터처럼 자체 CA 를 쓰는 OpenSearch 는 '서버 인증서 확인' 에서 CA 지문을 확인하고 신뢰하면 됩니다. 이 CA 는 OpenSearch 연결에만 씁니다.
- 권한: 7.3.2 의 문서 단위 권한(Technical Preview)이 보는 `ranger_role` 필드에 역할을 저장합니다. 역할이 없는 문서는 모두에게 보이므로 저장하지 않습니다. 실제 차단은 OpenSearch 의 Ranger 플러그인이 하며, '권한 적용 확인' 으로 켜져 있는지 볼 수 있습니다.
- 검색: 키워드(BM25), 텍스트 벡터, 이미지 벡터를 따로 검색해 순위로 합치고(RRF), 리랭커가 있으면 앞의 후보를 다시 정렬합니다. 이미지 벡터는 질문에 사진, 그림, 도면, 색상, 모양 같은 말이 있을 때만 쓰고, 이때는 이미지 결과와 글 결과를 번갈아 보여 줍니다.
- PDF 의 그림: 선과 도형으로 그린 도면도 쪽을 그려 보이는 그대로 오려 냅니다(`pdf_figures.py`, PDFium). 그림은 옆의 글과 가장 많이 겹치는 조각에 붙고, 쪽 번호가 함께 저장됩니다. 아주 작은 단추와 아이콘은 빼며, 표도 그림으로 함께 남을 수 있습니다.
- 이미지 읽기: 켜면 LLM 이 내용, 카테고리, 종류, 부분별 색상, 모양, 보이는 글자, 재질과 상표 같은 기타 정보, 상태를 읽어 검색에 넣습니다. 이미지 파일은 켜지 않아도 주요 색을 계산해 넣습니다. 읽은 값은 LLM 의 판단이라 틀릴 수 있습니다.
- 이미지 목록: 엑셀이나 CSV 를 이미지와 함께 올리면, 파일 이름(없으면 `EQ-001` 같은 번호)이 맞는 줄의 항목을 그대로 붙입니다. 첫 줄은 항목 이름입니다. `등급` 항목이 있으면 파일마다 그 등급으로 저장할 수 있습니다.
- 색인: nori 와 ICU 플러그인이 있으면 형태소로 나누고 전각 문자를 통일합니다. 없으면 두 글자씩 나눕니다. `RJ-104` 같은 코드는 `text.ident` 에 통째로 색인합니다.
- 모델: GPU 가 없으면 `model_server/` 를 CAI 앱으로 띄워 세 모델을 함께 쓸 수 있습니다 ([안내](../model_server/README.md)).
- 예전 버전으로 만든 인덱스는 검색은 되지만 문서를 더 넣을 수 없습니다. 새 인덱스 이름으로 다시 넣으세요.
- 인덱스: `docs_이름` 에 본문 조각, `docs_이름_images` 에 이미지가 들어갑니다. 두 인덱스에 같은 역할을 저장합니다.
- 이미지 링크: 조각의 `text` 끝에 `![문서명](/doc-image/인덱스/이미지ID)`, `images` 필드에 `{id, url, page, caption, info}`(info 는 목록 정보와 읽은 특징의 `[이름, 값]` 목록) 이 들어갑니다. 상대 주소이므로 챗봇도 같은 경로를 두고, 묻는 사람의 권한으로 `_search`(ids) 를 불러 이미지를 돌려주면 됩니다. `GET /인덱스/_doc/ID` 는 문서 단위 권한이 걸리지 않으므로 쓰면 안 됩니다.
- 원본: 저장할 때 HDFS 나 Ozone 폴더를 고르면 `폴더/등급/인덱스/파일명` 으로 보관하고, 등급을 바꾸면 원본도 옮깁니다. 조각의 `source_uri` 에 위치가 들어갑니다. **문서 단위 권한은 검색에만 걸리고 원본 파일에는 걸리지 않습니다.** 그래서 등급마다 폴더를 나누고, 등급의 역할만 읽도록 폴더의 Ranger 정책(`cm_hdfs`, `cm_ozone`)을 함께 맞춥니다(이름이 `OM docs ` 로 시작). 이 정책은 등급의 역할 그대로 다시 쓰이므로 Ranger 에서 직접 고치지 마세요. HDFS 의 등급 폴더는 앱 계정만 볼 수 있게 만들고(700), Ozone 은 볼륨과 버킷의 읽기 권한이 따로 필요합니다. 기본값은 '역할이 없는 사람은 모두 막기' 로, `all - path` 처럼 다른 정책이 연 접근도 등급 폴더에서는 거부합니다(Deny all other accesses, 앱 계정은 항상 허용). OpenSearch 가 다른 클러스터에 있으면 두 클러스터의 Ranger 에 같은 이름의 역할이 있어야 합니다. 서비스 이름은 RANGER_HDFS_SERVICE, RANGER_OZONE_SERVICE 로 바꿉니다. 파일은 앱을 배포한 사람의 권한으로 이 앱이 있는 클러스터에 저장합니다.
- 넣은 문서의 이름, 역할, id 목록은 앱의 데이터 폴더 `documents.json` 에 있으며, 역할 변경과 삭제에 필요하므로 지우지 마세요.
- 환경변수(선택): OPENSEARCH_URL, OPENSEARCH_AUTH(kerberos/basic/knox), OPENSEARCH_USER, OPENSEARCH_PASSWORD, EMBED_BASE_URL, EMBED_MODEL, EMBED_INPUT(none/e5/nvidia), EMBED_API_KEY, IMAGE_EMBED_MODEL, IMAGE_EMBED_BASE_URL, RERANK_MODEL, RERANK_BASE_URL, RERANK_TOP(30)

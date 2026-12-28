# Cloudera Ontology Manager

<details open>
<summary><b>🇰🇷 한국어</b></summary>

<br>

데이터 적재 → 온톨로지 자동 생성 또는 온톨로지 구성 → 온톨로지 그래프 → 권한 설정을 한 화면에서 이어서 하는 CAI Application 입니다 (Flask + HTML/CSS/JS).

화면을 보며 따라가려면 [첫 README](../README.md) 를 보세요.

| 메뉴 | 하는 일 |
|---|---|
| 데이터 적재 | HDFS/Ozone 폴더에 데이터와 DDL 을 올리고 Impala Iceberg v2 테이블을 만듭니다 (일괄 / 단건) |
| 온톨로지 자동 생성 | 업무지시서나 용어집 없이 테이블 구조(원하면 데이터 몇 행)만 보고 분류, 태그, 용어, 관계, 권한을 제안합니다. 확인하고 적용하는 방법은 온톨로지 구성과 같습니다 |
| 온톨로지 구성 | 업무지시서와 정의서(docx, xlsx, md, txt)를 테이블·컬럼과 매핑해 Atlas 분류(태그), 용어, 테이블 관계를 제안하고, 확인한 것만 적용합니다 |
| 온톨로지 그래프 | Atlas 에서 읽은 테이블을 관계와 리니지로 이어 보여 줍니다. 테이블을 누르면 컬럼, 태그, 용어, Ranger 정책, 리니지가 나옵니다. 관계를 등록·해제할 수 있습니다 |
| 권한 설정 | 적용한 태그로 Ranger 태그 정책(조회 허용 / 차단 / 마스킹)을 만듭니다 |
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
- Ranger 정책을 만들려면 그 사용자에게 태그 서비스(`cm_tag`)의 정책 관리 권한이 있어야 합니다.

## 환경변수 (선택)

`ATLAS_URL` `RANGER_URL` `ATLAS_RANGER_AUTH`(kerberos, basic, knox) `RANGER_HIVE_SERVICE` `ATLAS_RELATION_TAG` `RANGER_TAG_SERVICE` `ATLAS_GLOSSARY` `KNOX_GATEWAY_URL` `KNOX_SSO_PATH` `KNOX_TOKEN_PATH` `CA_BUNDLE`
`LLM_BASE_URL` `LLM_MODEL` `LLM_AUTH`(cdp, token) `CDP_ENDPOINT_URL` `CDP_ACCESS_KEY_ID` `CDP_PRIVATE_KEY` `LLM_API_KEY` `ALLOWED_DATABASES` `ALLOWED_HDFS_PATHS`
`ALLOWED_OZONE_PATHS` `OZONE_SERVICE_ID` `LOCK_SETTINGS=1`(설정 변경 잠금) `MAX_UPLOAD_MB`(기본 2048)

설정과 작업 기록은 `~/.ontology_manager/` 에 저장됩니다.

## 테스트

`pip install pytest && python -m pytest tests`. 가짜 HDFS, Impala, Atlas, Ranger, LLM 을 쓰므로 실제 클러스터의 권한과 API 버전 차이는 확인하지 못합니다.

## 문서 적재와 문서 단위 권한

PDF, Word, PowerPoint, 한글(HWPX), TXT, MD 의 글과 이미지를 꺼내 OpenSearch(Cloudera Semantic Search)에 임베딩과 함께 저장하고, 문서마다 볼 수 있는 Ranger 역할을 붙입니다. 앱 관리자(ADMIN_USERS, 프로젝트 소유자)만 씁니다.

- 준비: 관리 > 고급 설정 > 문서 검색 에서 OpenSearch 와 임베딩 엔드포인트를 연결하고, 권한 설정 > 문서 권한 에서 등급별 역할을 정합니다.
- 권한: 7.3.2 의 문서 단위 권한(Technical Preview)이 보는 `ranger_role` 필드에 역할을 저장합니다. 역할이 없는 문서는 모두에게 보이므로 저장하지 않습니다. 실제 차단은 OpenSearch 의 Ranger 플러그인이 하며, '권한 적용 확인' 으로 켜져 있는지 볼 수 있습니다.
- 인덱스: `docs_이름` 에 본문 조각, `docs_이름_images` 에 이미지가 들어갑니다. 두 인덱스에 같은 역할을 저장합니다.
- 이미지 링크: 조각의 `text` 끝에 `![문서명](/doc-image/인덱스/이미지ID)`, `images` 필드에 `{id, url, page, caption}` 이 들어갑니다. 상대 주소이므로 챗봇도 같은 경로를 두고, 묻는 사람의 권한으로 `_search`(ids) 를 불러 이미지를 돌려주면 됩니다. `GET /인덱스/_doc/ID` 는 문서 단위 권한이 걸리지 않으므로 쓰면 안 됩니다.
- 원본 파일은 저장하지 않습니다. 넣은 문서의 이름, 역할, id 목록은 앱의 데이터 폴더 `documents.json` 에 있으며, 역할 변경과 삭제에 필요하므로 지우지 마세요.
- 환경변수(선택): OPENSEARCH_URL, OPENSEARCH_AUTH(kerberos/basic/knox), OPENSEARCH_USER, OPENSEARCH_PASSWORD, EMBED_BASE_URL, EMBED_MODEL, EMBED_INPUT(none/e5/nvidia)

</details>

<details>
<summary><b>🇺🇸 English</b></summary>

<br>

A CAI Application that takes you from loading data to automatic or document-based ontology setup, the ontology graph and access control on one screen (Flask + HTML/CSS/JS).

For a walkthrough with screenshots, see the [main README](../README.md).

| Menu | What it does |
|---|---|
| Data load | Uploads data and DDL to an HDFS/Ozone folder and creates Impala Iceberg v2 tables (bulk / single) |
| Auto ontology | Suggests classifications, tags, terms, relationships and permissions from the table structure alone (and a few rows of data if you choose), with no documents. You review and apply them the same way as in Ontology setup |
| Ontology setup | Maps requirements and definition documents (docx, xlsx, md, txt) to tables and columns, suggests Atlas classifications (tags), terms and table relationships, and applies only what you confirm |
| Ontology graph | Shows tables read from Atlas, connected by relationships and lineage. Click a table to see its columns, tags, terms, Ranger policies and lineage. You can register and remove relationships |
| Access control | Creates Ranger tag policies (allow reading / deny / mask) from the applied tags |
| Admin | Basic settings: connection status, default connection and DB, LLM token. Advanced settings: Impala, storage (HDFS and Ozone), document search, ontology (Atlas and Ranger), LLM, tasks |

## Display language

By default the app follows the browser's language: Korean when it is Korean, and English otherwise. In the Display settings menu at the top right you can choose Browser, 한국어 or English, and the choice is saved in this browser. `?lang=ko` or `?lang=en` in the address takes priority over both.

- English text is keyed by the Korean sentence: `static/en.js` for the screens and `messages_en.json` for server messages. Write new text as `T('sentence')` (screens) or `tr("sentence")` (server) and add the English to these files. `tests/test_i18n.py` finds missing sentences.
- Tag descriptions and image descriptions written by the LLM also follow the display language. Saved data such as existing tasks, terms and document level names is not translated.

## Atlas·Ranger authentication (Admin > Advanced settings > Ontology)

- **Kerberos** (default): connects directly with the ticket of the person who deployed the app. Knox is not needed. Only people listed in `ADMIN_USERS` can use it, and the audit log records the deployer.
- **User name and password**: each person connects directly with their own account. The password is kept only in memory, for up to 8 hours.
- **Knox token**: use this when the addresses go through Knox.

## How Excel tables are read directly

If the header row has the names below, the table is copied as is, without the LLM. Other sheets are treated as text and read by the LLM.
Glossary (`Term`, `Definition`) / Tag mapping (`Table`, `Column`, `Tag`) / Permissions (`Tag`, `Permission`, `Role`, `Masking`) / Relationships (`Table`, `Column`, `Ref Table`, `Ref Column`, `Relation`)

## Table relationships

Relationships are stored on Atlas columns as the `JOIN_KEY` classification (attributes `refTable`, `refColumn`, `relationName`). You can change the name in Admin, and other classifications also appear in the graph if they have `refTable` and `refColumn` attributes. Up to 150 tables are drawn at a time.

Loaded source files (HDFS and Ozone) are recorded in Atlas as a `Process` (with `.om_load.` in its name) and shown as dashed boxes in the graph. For tables loaded earlier, connect them in Ontology graph > Relationships > Source file.

## Deployment

1. Put `ontology_manager/` in the project root.
2. New Application: Script `ontology_manager/run.py`, PBJ Workbench with Python 3.10 or later, 2 vCPU / 4 GiB, unauthenticated access off.
3. Environment variables: `IMPALA_CONNECTION_NAME`, `ADMIN_USERS` (comma-separated). The rest can be entered on the Admin screen.

## Permissions

- **Loading and connection settings** run with the Kerberos permissions of the person who deployed the app, so only `ADMIN_USERS` and the project owner can use them.
  If neither can be determined, everyone who can open the app can use them, so be sure to set `ADMIN_USERS`.
- **Atlas and Ranger** follow the authentication method above. Tokens and passwords are not saved to files.
- To create Ranger policies, the user needs policy administration permission for the tag service (`cm_tag`).

## Environment variables (optional)

`ATLAS_URL` `RANGER_URL` `ATLAS_RANGER_AUTH`(kerberos, basic, knox) `RANGER_HIVE_SERVICE` `ATLAS_RELATION_TAG` `RANGER_TAG_SERVICE` `ATLAS_GLOSSARY` `KNOX_GATEWAY_URL` `KNOX_SSO_PATH` `KNOX_TOKEN_PATH` `CA_BUNDLE`
`LLM_BASE_URL` `LLM_MODEL` `LLM_AUTH`(cdp, token) `CDP_ENDPOINT_URL` `CDP_ACCESS_KEY_ID` `CDP_PRIVATE_KEY` `LLM_API_KEY` `ALLOWED_DATABASES` `ALLOWED_HDFS_PATHS`
`ALLOWED_OZONE_PATHS` `OZONE_SERVICE_ID` `LOCK_SETTINGS=1`(locks settings) `MAX_UPLOAD_MB`(default 2048)

Settings and task records are saved in `~/.ontology_manager/`.

## Tests

`pip install pytest && python -m pytest tests`. The tests use fake HDFS, Impala, Atlas, Ranger and LLM services, so they cannot check the permissions or API version differences of a real cluster.

## Document loading and document-level access control

Extracts text and images from PDF, Word, PowerPoint, Hangul (HWPX), TXT and MD files, saves them with embeddings in OpenSearch (Cloudera Semantic Search), and sets the Ranger roles that can view each document. Only app administrators (`ADMIN_USERS` and the project owner) can use this.

- Preparation: connect OpenSearch and the embedding endpoint in Admin > Advanced settings > Document search, then set the roles for each level in Access control > Document access.
- Access: roles are saved in the `ranger_role` field used by document-level access control in 7.3.2 (Technical Preview). A document with no role is visible to everyone, so it is not saved. The Ranger plugin in OpenSearch does the actual blocking; use 'Check access control' to see whether it is on.
- Indexes: `docs_name` holds the text chunks and `docs_name_images` holds the images. The same roles are saved in both.
- Image links: the `text` of a chunk ends with `![document](/doc-image/index/imageID)`, and the `images` field contains `{id, url, page, caption}`. These are relative addresses, so a chatbot should provide the same path and return the image by calling `_search` (ids) with the permissions of the person asking. Do not use `GET /index/_doc/ID`, because document-level access control does not apply to it.
- Source files are not saved. The names, roles and id lists of loaded documents are in `documents.json` in the app data folder. They are needed to change roles and delete documents, so do not delete this file.
- Environment variables (optional): OPENSEARCH_URL, OPENSEARCH_AUTH (kerberos/basic/knox), OPENSEARCH_USER, OPENSEARCH_PASSWORD, EMBED_BASE_URL, EMBED_MODEL, EMBED_INPUT (none/e5/nvidia)

</details>

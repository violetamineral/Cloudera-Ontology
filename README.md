# Cloudera Ontology Manager (AMP)

<details open>
<summary><b>🇰🇷 한국어</b></summary>

<br>

데이터 적재 → 온톨로지 자동 생성 또는 온톨로지 구성 → 온톨로지 그래프 → 권한 설정을 한 화면에서 하는 Cloudera AI 앱입니다. 화면은 브라우저 언어에 맞춰 한국어나 영어로 나옵니다. 기능 설명은 [ontology_manager/README.md](ontology_manager/README.md) 에 있습니다.

## 화면으로 보는 흐름

제조 테스트 데이터(제품, 작업자, 생산 실적, 품질 검사 테이블 4개)로 찍은 예시 화면입니다. 2번과 3번은 둘 중 하나만 해도 됩니다.

### 1. 데이터 적재
데이터 파일과 DDL 을 끌어 놓으면 파일 이름으로 테이블을 찾아 줍니다. **점검**을 누르면 실행할 DDL 을 먼저 볼 수 있고, 확인한 뒤 Iceberg 테이블로 적재합니다.

![데이터 적재 화면](docs/images/ko-1-load.jpg)

### 2. 온톨로지 자동 생성 (문서가 없을 때)
테이블 이름, 컬럼, 설명을 LLM 이 읽고 분류(태그), 용어, 관계, 권한을 제안합니다. 근거를 보고 고치거나 체크를 뺀 뒤 Atlas 에 적용합니다.

![온톨로지 자동 생성 화면](docs/images/ko-2-auto.jpg)

### 3. 온톨로지 구성 (업무지시서나 용어집이 있을 때)
문서를 올리면 내용을 테이블과 컬럼에 매핑합니다. Excel 표는 그대로 읽고, Word 는 LLM 이 읽습니다. 문서의 어느 부분에서 나온 제안인지 함께 보여 줍니다.

![온톨로지 구성 화면](docs/images/ko-3-setup.jpg)

### 4. 온톨로지 그래프
적용한 결과를 테이블 관계로 보여 줍니다. 테이블을 누르면 그 테이블을 적재한 원본 파일이 점선 상자로 나타납니다.

![온톨로지 그래프 화면](docs/images/ko-4-graph.jpg)

같은 화면의 상세 창에는 컬럼별 태그와 용어, 관계, Ranger 정책, 리니지가 나옵니다. 리니지는 파일 적재, SQL 처럼 어떤 작업이었는지 구분해 보여 줍니다.

![테이블 상세와 리니지 화면](docs/images/ko-5-detail.jpg)

### 5. 권한 설정
붙인 태그마다 조회 허용, 차단, 마스킹과 대상을 정합니다. **미리 보기**로 확인한 뒤 Ranger 태그 정책으로 적용합니다.

![권한 설정 화면](docs/images/ko-6-access.jpg)

## 배포

**Git 저장소로** : 이 폴더를 Git 저장소에 올린 뒤, Cloudera AI Workbench 의 AMPs 에서 외부 저장소로 배포하거나 새 프로젝트의 AMP 에 저장소 주소를 넣습니다. AMP 카탈로그에 등록하려면 Site Administration > AMPs 에서 카탈로그를 추가합니다. 저장소는 로그인 없이 `git clone` 할 수 있어야 합니다.

**zip 으로** : Git 을 쓸 수 없으면 zip 을 새 프로젝트의 로컬 파일로 올립니다. 설치 단계가 자동으로 시작되지 않으면 아래를 직접 합니다.
1. 세션(PBJ Workbench, Python 3.12)에서 `setup/install_dependencies.py` 실행
2. Applications > New Application, Script `ontology_manager/run.py`, 2 vCPU / 4 GiB, 환경변수는 `.project-metadata.yaml` 참고

## 배포하기 전에

- Kerberos 로 접속하려면 앱을 배포하는 사람이 User Settings > Hadoop Authentication 에서 먼저 인증해야 합니다.
- 파이썬 패키지를 받을 수 있어야 합니다 (pypi.org 또는 사내 미러).
- 주소를 모르면 비워 두고 배포한 뒤 앱의 관리 화면에서 넣어도 됩니다.

## 비밀값

비밀번호, 토큰, CDP Private Key 는 AMP 설정에 적지 마세요. 프로젝트 환경변수는 공동 작업자가 볼 수 있습니다. 배포한 뒤 앱의 관리 화면에서 입력하세요. 메모리에만 두므로 앱을 재시작하면 다시 넣어야 합니다.

</details>

<details>
<summary><b>🇺🇸 English</b></summary>

<br>

This Cloudera AI app takes you from loading data to automatic or document-based ontology setup, the ontology graph and access control on one screen. The screens are shown in Korean or English, following the browser's language. For a description of the features, see [ontology_manager/README.md](ontology_manager/README.md).

## How it works, screen by screen

These example screens use manufacturing test data: four tables for products, workers, production and quality inspection. The data itself is in Korean. You only need one of steps 2 and 3.

### 1. Data load
Drop in data files and DDL, and the app matches them to tables by file name. **Check** shows the DDL before anything runs; then you load the files as Iceberg tables.

![Data load screen](docs/images/en-1-load.jpg)

### 2. Auto ontology (when you have no documents)
The LLM reads table names, columns and comments, and suggests classifications (tags), terms, relationships and permissions. Check the evidence, edit or clear any item, then apply to Atlas.

![Auto ontology screen](docs/images/en-2-auto.jpg)

### 3. Ontology setup (when you have work instructions or a glossary)
Upload documents to map their content to tables and columns. Excel tables are read directly and Word documents are read by the LLM. Each suggestion shows the part of the document it came from.

![Ontology setup screen](docs/images/en-3-setup.jpg)

### 4. Ontology graph
Shows what you applied as relationships between tables. Click a table to show the source file it was loaded from as a dashed box.

![Ontology graph screen](docs/images/en-4-graph.jpg)

The details on the same screen list tags and terms by column, relationships, Ranger policies and lineage. Lineage shows what kind of work moved the data, such as a file load or SQL.

![Table details and lineage screen](docs/images/en-5-detail.jpg)

### 5. Access control
For each tag, choose allow, deny or mask and who it applies to. Review it with **Preview**, then apply it as a Ranger tag policy.

![Access control screen](docs/images/en-6-access.jpg)

## Deployment

**From a Git repository**: Put this folder in a Git repository. Then deploy it from an external repository in AMPs in Cloudera AI Workbench, or enter the repository address under AMP when you create a new project. To add it to the AMP catalog, add the catalog in Site Administration > AMPs. It must be possible to `git clone` the repository without logging in.

**From a zip file**: If you cannot use Git, upload the zip as local files for a new project. If the installation steps do not start automatically, do the following yourself.
1. Run `setup/install_dependencies.py` in a session (PBJ Workbench, Python 3.12)
2. Applications > New Application, Script `ontology_manager/run.py`, 2 vCPU / 4 GiB. For the environment variables, see `.project-metadata.yaml`

## Before you deploy

- To connect with Kerberos, the person deploying the app must first authenticate in User Settings > Hadoop Authentication.
- Python packages must be available for download (pypi.org or an internal mirror).
- If you do not know the addresses, you can leave them empty, deploy, and enter them later on the app's Admin screen.

## Secrets

Do not put passwords, tokens or the CDP Private Key in the AMP settings. Collaborators can see project environment variables. Enter them on the app's Admin screen after deployment. They are kept only in memory, so you must enter them again after the app restarts.

</details>

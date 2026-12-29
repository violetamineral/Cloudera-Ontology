# Cloudera Ontology Manager (AMP)

**한국어** | [English](README.en.md)

데이터 적재 → 온톨로지 자동 생성 또는 온톨로지 구성 → 권한 설정 → 온톨로지 그래프를 한 화면에서 하는 Cloudera AI 앱입니다. 화면은 브라우저 언어에 맞춰 한국어나 영어로 나옵니다. 기능 설명은 [ontology_manager/README.md](ontology_manager/README.md) 에 있습니다.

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

### 4. 권한 설정
붙인 태그마다 조회 허용, 차단, 마스킹과 대상을 정합니다. 마스킹은 Custom 식을 포함해 Cloudera 가 지원하는 방식을 모두 쓸 수 있습니다. **미리 보기**로 확인한 뒤 Ranger 태그 정책으로 적용합니다.

![권한 설정 화면](docs/images/ko-4-access.jpg)

### 5. 온톨로지 그래프
적용한 결과를 테이블 관계로 보여 줍니다. 테이블을 누르면 그 테이블을 적재한 원본 파일이 점선 상자로 나타납니다.

![온톨로지 그래프 화면](docs/images/ko-5-graph.jpg)

같은 화면의 상세 창에는 컬럼별 태그와 용어, 관계, Ranger 정책, 리니지가 나옵니다. 리니지는 원천, 적재, 스테이징, 테이블, 사용처를 동그라미로 이어 보여 주고, 동그라미를 누르면 상세가 나옵니다. 아래 업무 용어를 누르면 연결된 테이블이 그래프에서 강조됩니다.

![테이블 상세와 리니지 화면](docs/images/ko-6-detail.jpg)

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

# Cloudera Ontology Manager (AMP)

<details>
<summary><b>🇰🇷 한국어</b></summary>

<br>

데이터 적재 → 온톨로지 자동 생성 또는 온톨로지 구성 → 온톨로지 그래프 → 권한 설정을 한 화면에서 하는 Cloudera AI 앱입니다. 기능 설명은 [ontology_manager/README.md](ontology_manager/README.md) 에 있습니다.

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

<details open>
<summary><b>🇺🇸 English</b></summary>

<br>

This Cloudera AI app takes you from loading data to automatic or document-based ontology setup, the ontology graph and access control on one screen. The screens are shown in Korean or English, following the language set in Chrome. For a description of the features, see [ontology_manager/README.md](ontology_manager/README.md).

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

# Cloudera Ontology Manager (AMP)

적재 → 온톨로지 구성 → 권한 설정 → 온톨로지 그래프를 한 화면에서 하는 Cloudera AI 앱입니다. 기능 설명은 [ontology_manager/README.md](ontology_manager/README.md) 에 있습니다.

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

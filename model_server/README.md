# 문서 검색용 모델 서버

GPU 가 없어도 CAI 안에서 텍스트 임베딩, 이미지 임베딩, 리랭커를 함께 띄웁니다. Ontology Manager 와 NL2SQL-V2 가 이 서버 하나를 같이 씁니다.

| 역할 | 기본 모델 | 라이선스 | 바꾸는 환경변수 |
|---|---|---|---|
| 텍스트 임베딩 (1,024차원) | `BAAI/bge-m3` | MIT | `EMBED_MODEL` |
| 이미지 임베딩 (768차원) | `google/siglip2-base-patch16-224` | Apache-2.0 | `IMAGE_EMBED_MODEL` |
| 리랭커 | `BAAI/bge-reranker-v2-m3` | Apache-2.0 | `RERANK_MODEL` |

이 서버는 위 모델과 같은 계열(XLM-RoBERTa 임베딩·리랭커, SigLIP)만 지원합니다. Qwen3-VL 같은 모델은 GPU 서버의 vLLM 으로 띄우고 앱의 주소와 모델 ID 를 바꾸세요. 임베딩 모델을 바꾸면 새 인덱스에 문서를 다시 넣어야 합니다.

## 배포

1. **Applications > New Application**: Script `model_server/run.py`, Python 3.10 이상, 4 vCPU / 8 GiB. 온톨로지 앱과 다른 Python 버전을 고르면 패키지가 섞이지 않습니다. 인증 없는 접근은 켜지 마세요.
2. 처음에는 패키지와 모델(약 6 GB)을 내려받습니다. 앱 주소를 열어 세 모델이 모두 "준비됨" 인지 봅니다. 모델은 프로젝트의 `~/.cache/huggingface` 에 남아 다음부터는 받지 않습니다.
3. **User Settings > API Keys** 에서 Audience 가 Application 인 키를 만듭니다. 이 앱을 열 수 있는 사용자의 키여야 합니다.
4. 두 앱에 같은 값을 넣습니다.

| 항목 | 값 |
|---|---|
| 임베딩 주소 | `https://<이 앱의 주소>/v1` |
| 텍스트 / 이미지 / 리랭커 모델 ID | 위 표의 이름 그대로 |
| 입력 방식 | 그대로 보냄 (`none`) |
| 토큰 | 3번의 API 키 |

## 속도 (4 vCPU / 8 GiB 에서 한 번 잰 값)

리랭커가 가장 느립니다. 480자 글 30개를 정렬하는 데 약 14초 걸렸으니, CPU 로 쓸 때는 앱의 "다시 정렬할 후보 수"를 10 안팎으로 두세요. 이미지 한 장은 약 0.5초, 짧은 질문의 이미지용 임베딩도 약 0.5초였습니다 (첫 요청은 더 걸립니다).

## 인터넷이 막힌 환경

다른 곳에서 `huggingface-cli download <모델> --local-dir <폴더>` 로 받아 프로젝트에 올리고, 환경변수에 폴더 경로를 넣습니다. 앱의 모델 ID 에는 폴더 이름을 적습니다.
예: `EMBED_MODEL=/home/cdsw/models/bge-m3` 이면 모델 ID 는 `bge-m3`

## 테스트

`python -m pytest tests` 는 아주 작은 무작위 모델로 동작만 확인합니다.

# Axyne 백엔드 서버

Solis 기반의 Axyne 백엔드 서버입니다. 외부 의존성 없이 Python 표준 라이브러리,
SQLite, 로컬 아티팩트 저장소로 실행할 수 있습니다.

## 빠른 시작

저장소 루트에서 실행합니다.

```bash
python3 -m server
```

서버 기본 주소는 `http://127.0.0.1:8080`입니다.

상태 확인:

```bash
curl http://127.0.0.1:8080/healthz
curl http://127.0.0.1:8080/readyz
```

`/api/v1/...`와 `/v1/...` 경로를 모두 지원합니다. API 명세서 기준 클라이언트는
`/api/v1` prefix를 사용하면 됩니다.

## 환경변수 설정

서버는 저장소 루트의 `.env` 파일을 자동으로 읽습니다. 먼저 예시 파일을 복사한 뒤
필요한 값을 수정하세요.

```bash
cp .env.example .env
python3 -m server
```

`.env`가 없을 때는 셸에서 `export`하거나 한 줄 명령 앞에 환경변수를 지정해도 됩니다.
이미 셸에 설정된 환경변수는 `.env`보다 우선합니다.

```bash
export AXYNE_HOST=0.0.0.0
export AXYNE_PORT=8080
export AXYNE_DATABASE=data/axyne.db
export AXYNE_PUBLIC_BASE_URL=https://api.example.com
export AXYNE_ARTIFACT_SECRET='충분히-긴-무작위-서명키'
python3 -m server
```

`.env`에는 실제 OAuth secret이나 운영용 서명 키를 커밋하지 마세요. `.env`와 로컬
데이터 디렉터리는 `.gitignore`에 등록되어 있습니다. 전체 예시는
[`.env.example`](.env.example) 파일에서 확인할 수 있습니다.

환경변수 목록:

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `AXYNE_HOST` | `127.0.0.1` | 서버가 바인딩할 호스트 |
| `AXYNE_PORT` | `8080` | 서버 포트 |
| `AXYNE_DATABASE` | `data/axyne.db` | SQLite 데이터베이스 파일 |
| `AXYNE_REQUEST_ID_HEADER` | `X-Request-ID` | 요청 ID 헤더 이름 |
| `AXYNE_MAX_BODY_BYTES` | `5242880` | 요청 본문 최대 크기(바이트) |
| `AXYNE_MAX_ARTIFACT_BYTES` | `1073741824` | IDE 릴리즈 아티팩트 업로드 최대 크기(바이트) |
| `AXYNE_PUBLIC_BASE_URL` | `http://127.0.0.1:8080` | OAuth callback 및 서명된 아티팩트 URL 생성에 사용할 외부 주소 |
| `AXYNE_ARTIFACT_SECRET` | `development-only-change-me` | 다운로드·업로드 서명에 사용하는 키 |
| `AXYNE_GITHUB_OAUTH_CLIENT_ID` | 비어 있음 | GitHub OAuth client ID |
| `AXYNE_GITHUB_OAUTH_CLIENT_SECRET` | 비어 있음 | GitHub OAuth client secret |
| `AXYNE_GOOGLE_OAUTH_CLIENT_ID` | 비어 있음 | Google OAuth client ID |
| `AXYNE_GOOGLE_OAUTH_CLIENT_SECRET` | 비어 있음 | Google OAuth client secret |

숫자 변수(`AXYNE_PORT`, `AXYNE_MAX_BODY_BYTES`, `AXYNE_MAX_ARTIFACT_BYTES`)에 숫자가 아닌 값을 넣으면 서버가
시작되지 않습니다. 운영 환경에서는 `AXYNE_ARTIFACT_SECRET`을 반드시 별도의 무작위
비밀값으로 설정하고 저장소에 커밋하지 마세요.

### OAuth 설정

OAuth를 사용하려면 provider 콘솔에 다음 callback URL을 등록해야 합니다.

```text
https://api.example.com/api/v1/auth/oauth/github/callback
https://api.example.com/api/v1/auth/oauth/google/callback
```

그리고 다음처럼 설정합니다.

```bash
export AXYNE_PUBLIC_BASE_URL=https://api.example.com
export AXYNE_GITHUB_OAUTH_CLIENT_ID=...
export AXYNE_GITHUB_OAUTH_CLIENT_SECRET=...
export AXYNE_GOOGLE_OAUTH_CLIENT_ID=...
export AXYNE_GOOGLE_OAUTH_CLIENT_SECRET=...
```

client ID 또는 client secret 중 하나라도 설정되지 않은 provider는
`oauth_not_configured` 오류를 반환합니다.

## 데이터와 아티팩트

- SQLite 데이터베이스: `AXYNE_DATABASE` 경로
- 플러그인·릴리즈 파일: 데이터베이스 파일의 부모 디렉터리 아래 `artifacts/`
- 첫 실행 시 필요한 디렉터리와 SQLite 스키마가 자동으로 생성됩니다.

## 플러그인 패키지와 게시

IDE와 서버는 같은 플러그인 패키지 형식을 사용합니다. 패키지는 루트에
`manifest.json`이 있는 zip 파일이며, 모든 항목은 zip 루트 안에 있어야 합니다
(`..`나 절대 경로는 거부).

| manifest 필드 | 필수 | 설명 |
| --- | --- | --- |
| `id` | ✓ | 소문자 slug(`a-z`, `0-9`, `.`, `-`). 마켓플레이스 식별자 |
| `name` | ✓ | 표시 이름 |
| `version` | ✓ | `MAJOR.MINOR.PATCH` |
| `description`, `category`, `license`, `author` | | 마켓플레이스 표시 정보 |
| `platforms` | | `windows`, `macos` 중 지원 플랫폼. 비우면 전체 |
| `minIdeVersion`, `maxIdeVersion` | | 호환 IDE 버전 범위 |
| `changelog` | | 버전 변경 사항 |

IDE가 실행하는 `commands`, `activation`, `requires` 같은 필드는 Axyne 저장소의
플러그인 문서를 따르며, 서버는 저장만 하고 해석하지 않습니다.

로컬 패키지는 운영 도구로 한 번에 게시할 수 있습니다. 계정이 없으면 만들고,
플러그인 등록, 버전 생성, 업로드, 게시를 순서대로 처리합니다. 이 도구는 운영자
작업이므로 심사 대기열을 거치지 않습니다.

```bash
python3 -m server.publish_plugin ../Axyne-plugins/dist/slint-preview-1.0.0.zip \
  --email ops@axyne.dev --password '충분히-긴-비밀번호' --display-name Native
```

## 테스트

```bash
python3 -m compileall -q server tests
python3 -m unittest discover -s tests -p 'test_server_*.py' -v
git diff --check
```

## 주요 API 영역

- 인증: 회원가입, 로그인, OAuth, refresh, logout, 현재 사용자 조회
- 마켓플레이스: 플러그인 목록·상세·검색·카테고리·호환성·다운로드
- 개발자: 플러그인 및 버전 등록·수정·삭제·게시 요청·통계
- 관리자: 승인·거절·차단, 신고, 감사 로그, 통계
- IDE 릴리즈: 생성·아티팩트 업로드·게시·철회·최신 버전·업데이트 확인

상세 path, method, query, 응답 형식은 Notion의 `API 명세서 v1`을 기준으로 합니다.

# 새로고침 노출 레이더

주식회사 새로고침, 김희상 대표가 나오는 뉴스·블로그·카페·지식iN·웹문서·영상을 1시간마다 찾아 모으는 프로그램.

- 화면: https://ds4eqm-lgtm.github.io/brand-radar/
- 자동 수집: `.github/workflows/collect.yml` (매시 17분, 깃허브 액션)
- 수집기: `scripts/collect.py` (파이썬 표준 라이브러리만 씀)
- 검색어·빼는 말·숨김: `config.json` (화면 설정에서 고침)
- 모은 자료: `data` 브랜치의 `items.json`, `status.json`, `search.json`

## 출처와 키

키는 저장소 Settings, Secrets and variables, Actions 에 넣는다. 없는 출처는 건너뛴다.

| 출처 | 넣을 이름 | 찾는 곳 |
| --- | --- | --- |
| 구글 뉴스 | 필요 없음 | 뉴스 |
| 네이버 | `NAVER_ID`, `NAVER_SECRET` | 뉴스, 블로그, 카페, 지식iN, 웹문서 |
| 다음 | `KAKAO_KEY` | 웹문서, 블로그, 카페, 영상 |
| 유튜브 | `YT_KEY` | 영상, 숏츠 (3시간마다) |
| 휴대폰 알림 | `NTFY_TOPIC` | 새 글 잡히면 ntfy 알림 |
| 구글 알리미 | 필요 없음 | 설정에 RSS 주소 넣기 |

## 보관

네이버 검색 API 약관이 서버 보관을 21일까지로 정해서, 모든 출처를 마지막으로 검색에 잡힌 날부터 21일만 보관한다.
검색에 계속 잡히는 글은 계속 남는다. 인스타그램·틱톡·오늘의집은 공개 검색 통로가 없어 화면의 바로가기로 연다.

<h1><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner.svg">
  <img src="docs/assets/banner-light.svg" alt="monhooks">
</picture></h1>

PC의 자동 작업을 실행하고, 기대한 결과가 제때 남았는지 확인합니다.

[![MIT](https://img.shields.io/badge/license-MIT-776916?style=flat)](LICENSE) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-776916?style=flat) ![Standard library](https://img.shields.io/badge/dependencies-stdlib-776916?style=flat) [![Tests on main](https://img.shields.io/github/actions/workflow/status/T7H7N/monhooks/tests.yml?branch=main&label=tests&style=flat)](https://github.com/T7H7N/monhooks/actions/workflows/tests.yml)

**[빠른 시작](#빠른-시작)**　·　[English](README.md)

### 어떤 문제를 푸나요?

Monhooks는 PC의 작은 자동 작업을 주기적으로 실행하고, 등록 대장과 실제 모듈·예약 작업·성공 흔적을 대조합니다.  
다른 작업이 계속 도는 동안 조용히 사라지거나 결과 갱신이 멈춘 작업을 드러냅니다.  
예약이 그대로 남아 있어도 성공 기록의 갱신이 멈췄는지 확인할 수 있습니다.

<table>
<tr>
  <td width="33%" valign="top"><img src="docs/assets/feature-1.svg" width="30" alt=""><br><strong>실행 주기</strong><br>모듈 폴더마다 실행할 시점과 명령을 정합니다.</td>
  <td width="33%" valign="top"><img src="docs/assets/feature-2.svg" width="30" alt=""><br><strong>작업 대장</strong><br>등록한 작업이 사라졌거나 성공 기록이 오래됐는지 확인합니다.</td>
  <td width="33%" valign="top"><img src="docs/assets/feature-3.svg" width="30" alt=""><br><strong>워치독</strong><br>코어의 종료와 심박 지연을 감시합니다.</td>
</tr>
</table>

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/workflow-compact.svg">
  <img src="docs/assets/workflow.svg" alt="Module execution, success evidence, and ledger checks">
</picture>

실행기는 주기가 된 모듈을 처리합니다. 대장 검사는 별도로 실행해 목록과 성공 기록을 대조합니다.

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/usage-compact.svg">
  <img src="docs/assets/usage.svg" alt="A ledger check reports the sample command as healthy">
</picture>

예제 폴더에서 대장을 확인한 출력 중 sample-command의 결과입니다.

## 빠른 시작

Python 3.9 이상에서 공개판 폴더를 열고 다음 명령을 실행합니다. 실행 파일 이름이 `python3`인 환경에서는 그 이름을 씁니다.

```console
python -B -m monhooks --root examples modules list
python -B -m monhooks --root examples run-once
python -B -m monhooks --root examples status
python -B -m monhooks --root examples ledger check
python -B watchdog.py --root examples --help
```

예시 모듈은 `aging-file`(외부 신호 파일 감시), `free-space`(작업 폴더 볼륨의 여유 공간 경고), `sample-command`(모듈 폴더 목록을 출력하는 스크립트 실행 및 완료 문구 확인)입니다. 예시 신호 파일이 하루보다 오래됐다면 수정 시각을 갱신합니다. 주기 실행에는 자체 작업 폴더를 사용합니다.

## 모듈 하나 만들기

`modules/` 바로 아래에 폴더를 만들고 `manifest.json`을 둡니다. `--root`의 기본은 현재 폴더입니다. 작업 폴더의 `monhooks.json`에서 `tick_seconds`(기본 5), `modules`(기본 `modules`), `ledger`(기본 `ledger.json`)를 바꿀 수 있습니다. 상대 경로는 작업 폴더에서 풉니다.

```json
{
  "name": "sample-job",
  "cadence": {"type": "interval", "seconds": 60},
  "execution": {"type": "script", "argv": ["{python}", "existing_job.py"]},
  "timeout_seconds": 5,
  "health_max_age": 180,
  "priority": 20,
  "enabled": true,
  "notify_failure": true
}
```

모듈은 `priority`(기본 100)가 작은 순서로 실행하고, 같은 값이면 이름순으로 실행합니다. `interval`은 마지막 시도 시작부터 초를 재고, `{"type":"cycle"}`은 매 회차에 실행합니다. `{"type":"daily","at":"08:30"}`은 현지 날짜마다 한 번 실행합니다. 설정 시각이 지난 뒤 처음 발견되거나 다시 켜진 모듈은 다음 날에 시작합니다. 이미 발견된 모듈은 같은 날 놓친 시각을 한 번 따라잡을 수 있습니다. 일일 작업을 실행하던 코어가 종료되면 해당 시도 기록을 보존합니다.

모듈을 켜고 끄는 데 재기동이 필요 없습니다. 예를 들어 `"enabled": true`를 `"enabled": false`로 바꾸면 다음 회차부터 건너뜁니다. 다시 `true`로 바꾸면 재개합니다.

기존 자동 작업을 그대로 거는 방법은 세 가지입니다.

- **스크립트 걸이**는 `{"type":"script","argv":["{python}","existing_job.py"]}`처럼 인자 배열을 사용합니다. 인터프리터가 필요한 스크립트는 배열에 그 이름을 넣습니다.
- **실행 파일 걸이**는 `{"type":"executable","argv":["./report-tool","--daily"]}`처럼 실행합니다.
- **파일 미러 걸이**는 외부 상주 프로그램이 갱신하는 파일의 수정 시각만 읽습니다. 선언에 `{"type":"file_mirror","path":"signal.txt"}`와 `"health_max_age":120`을 둡니다. 외부 프로그램은 직접 실행하지 않습니다. 주기의 기본은 매 회차입니다.

명령은 모듈 폴더에서 실행합니다. 프로그램 이름만 쓰면 실행 경로에서 찾고, 명시적인 상대 경로는 모듈 폴더에서 풉니다. 첫 인자의 `{python}`은 코어를 실행한 인터프리터를 가리킵니다. 스크립트 인자, 미러 파일 및 표식 파일은 모듈 폴더 밖의 기존 경로를 가리킬 수 있습니다.

건강은 프로세스 생존 여부와 관계없이 마지막 성공 기록이 얼마나 오래됐는지로 판단합니다. 모든 모듈에 초 단위 `health_max_age`를 둘 수 있고 파일 미러에는 필수입니다. 이 값을 넘기면 `status`가 `stale`을 표시하고, `notify_failure`가 켜져 있으면 경고를 보냅니다. 성공 기록이 아직 없는 실행형 모듈은 활성화 후 한 번의 건강 창을 받습니다. 미러 파일이 없으면 `stale`, 읽을 수 없거나 수정 시각이 미래이면 `unknown`입니다.

스크립트와 실행 파일은 종료 코드 0을 요구하며, 추가로 다음 성공 조건을 고를 수 있습니다. 늘 종료 코드 0을 반환하는 작업에는 실제 완료를 나타내는 별도 흔적이 필요합니다.

| 성공 방식 | 설정 예 | 판정 |
| --- | --- | --- |
| 종료 코드 | `"success":{"type":"exit_code"}` | 종료 코드 0이면 완료로 기록합니다. 기본값입니다. |
| 표식 파일 | `"success":{"type":"marker","path":"report.ok"}` | 이번 실행 중 새 파일이 생기거나 수정 시각이 앞선 기록보다 나중이어야 합니다. |
| 출력 문자열 | `"success":{"type":"output","contains":"report ready"}` | 이번 실행의 `stdout`과 `stderr`를 합친 내용에 해당 UTF-8 문자열이 있어야 합니다. 대소문자를 구분합니다. |

Python 함수도 자식 프로세스에서 실행할 수 있습니다. `execution`에 `{"type":"function","file":"job.py","callable":"run"}`을 넣습니다. 함수 인자에는 `name`, `started_at`(유닉스 초), `root`, `module_dir`, `state_dir`가 들어갑니다. 조용히 성공하려면 `None`, 통지를 보내려면 `kind`, `message`, 선택형 `key`가 있는 객체를 반환합니다.

| 선언 위치 | 쓸 수 있는 칸 | 조건 |
| --- | --- | --- |
| `manifest` | `name`, `cadence`, `execution`, `timeout_seconds`, `priority`, `enabled`, `notify_failure`, `health_max_age` | 소문자 이름은 고유해야 합니다. 실행형은 양수 시간 한도, 미러는 양수 건강 한도가 필요합니다. 두 스위치의 기본은 참입니다. |
| `cadence.cycle` | `type` | 매 회차에 실행합니다. |
| `cadence.interval` | `type`, `seconds` | 간격은 양수입니다. |
| `cadence.daily` | `type`, `at` | 현지 시각을 HH:MM으로 적습니다. |
| `execution.function` | `type`, `file`, `callable` | 모듈 폴더 안 Python 파일입니다. 함수 이름의 기본은 `run`입니다. |
| `execution.script`, `execution.executable` | `type`, `argv`, `success` | 인자 배열은 필수, 성공 판정 방식은 선택입니다. |
| `execution.file_mirror` | `type`, `path` | 일반 파일 경로가 필요합니다. 실행 시간 한도는 생략합니다. |
| `success.exit_code` | `type` | 스크립트와 실행 파일의 기본 판정입니다. |
| `success.marker` | `type`, `path` | 상대 경로는 모듈 폴더에서 풉니다. |
| `success.output` | `type`, `contains` | 비어 있지 않은 문자열이며 대소문자를 구분합니다. |

시도와 성공은 `state/runs.json`, 심박은 `state/heartbeat.json`, 사건은 `logs/events.jsonl`, 자식 출력은 `logs/<name>.log`에 남습니다. 로그 회전의 기본 설정은 `"logging":{"max_bytes":1048576,"backups":3}`입니다. `.1`이 가장 최근 보관본입니다. `backups`가 0이면 현재 파일만 보관합니다. 작업 폴더당 코어 하나를 잠금으로 보장합니다. `daemon`은 한 회차가 끝난 뒤 설정 간격만큼 기다립니다.

## 대장과 성공 흔적

`ledger.json`의 `routines` 배열 각 행에 이름 `name`, 담당 `owner`, 한 줄 목적 `purpose`, 종류 `kind`, 참조 `ref`(기본은 이름), 기대 간격 `expected_seconds`, 증거 `evidence`를 적습니다. 이름과 종류·참조 쌍은 고유해야 합니다. `grace_seconds`는 평소 허용할 지연, `active_since`는 활성화 뒤 처음 한 주기를 기다리게 하는 유닉스 초입니다. 중지한 행에는 `"enabled":false`와 비어 있지 않은 `reason`을 둡니다.

| 종류 | 실물 목록 | 성공 흔적 |
| --- | --- | --- |
| `module` | 작업 폴더에서 발견된 모듈 이름 | `{"type":"module_success"}`는 별도로 기록한 성공 시각을 읽습니다. 파일 표식도 쓸 수 있습니다. |
| `schedule` | Windows 예약 경로 또는 현재 사용자의 표식 있는 cron 작업 | `{"type":"file","path":"signals/report.ok"}`가 파일 수정 시각을 읽습니다. |
| `service` | 서비스 이름. 설정의 `"service_inventory":"signals"`는 `signals/worker.alive` 같은 이름을 읽습니다. | 서비스 작업 성공 뒤 갱신한 파일입니다. |

검증하려는 작업이 성공한 뒤 표식을 갱신합니다. 예약 항목이 남아 있어도 작업이 성공 표식을 쓰지 않을 수 있습니다. `"scheduler":{"type":"windows","folder":"\\Automation"}`은 현재 계정에서 볼 수 있는 지정 폴더와 하위 폴더를 조회합니다. 전체 `schtasks` 조회에 실패하면 Windows PowerShell로 범위를 좁혀 다시 조회합니다. `"scheduler":{"type":"cron"}`은 현재 사용자의 crontab을 읽습니다. 관리할 작업 바로 앞에 `# monhooks: example-job`을 쓰고 대장 참조에 `example-job`을 적습니다.

### 대조 원천 추가

JSON으로 된 훅이나 명령 목록은 경로, 목록 위치와 세 칸의 이름을 지정합니다.

```json
{
  "inventory_adapters": {
    "workspace-commands": {
      "type": "json_hooks",
      "path": "commands.json",
      "list_path": ["automation", "hooks"],
      "fields": {"event": "on", "condition": "filter", "target": "command"}
    }
  }
}
```

`commands.json`이 `{"automation":{"hooks":[{"on":"saved","filter":"images","command":"index-assets"}]}}`라면 대장에 `"kind":"workspace-commands"`와 `"ref":["saved","images","index-assets"]`를 적고 다른 필수 칸과 파일 증거를 채웁니다. 조건 없는 항목은 빈 문자열을 씁니다. 파일 최상위가 배열이면 `list_path`를 생략합니다. 조건이 바뀌면 비교 열쇠도 바뀝니다. 대장은 이 목록을 읽기만 합니다.

Python에서 `ledger.check`를 호출할 때 대조 원천을 더 연결할 수 있습니다. 예를 들어 `adapters={"catalog": InventoryAdapter(read_catalog, str)}`를 넘기고 작업 폴더 설정에는 `"inventory_adapters":{"assets":{"type":"catalog"}}`를 둡니다. 읽기 함수는 작업 폴더와 어댑터 설정을 받아 `Inventory(items, error)`를 반환합니다. `items`에는 정규화한 참조와 표시 이름을 담습니다. 두 자료형은 `monhooks.inventory`에서 가져옵니다.

### 대조 제외와 기동 유예

대장의 `exclusions`에 제외할 종류, 패턴, 사유를 적습니다. 예는 `"exclusions":[{"kind":"schedule","pattern":"\\Automation\\Generated-*","reason":"The scheduler recreates these names"}]`입니다. Windows 예약 경로는 대소문자를 구분하지 않습니다. 세 칸 열쇠는 공백을 뺀 JSON 문자열에 패턴을 적용합니다. 제외 결과에는 사유가 나옵니다.

`ledger check`는 `healthy`, `pending`, `overdue`, `unregistered`, `missing`, `inactive`, `unknown`, `disabled`, `excluded`를 표시합니다. 읽을 수 있는 실물 목록에 참조가 없으면 `missing`, 조회가 실패하면 `unknown`일 수 있습니다. 부팅 이후 또는 감지 가능한 Windows 대화형 로그온 이후 900초 안이면 지연을 `pending`으로 둡니다. 부팅 시각을 확인하지 못하면 지연은 `unknown`입니다. `boot_grace_seconds`로 시간을 조정할 수 있으며 0은 유예를 끕니다.

`status`와 `ledger check`는 결과를 출력합니다. 정기 대조는 따로 예약합니다. 대조 이상, 미확인, 조회 오류는 종료 코드 1입니다. `run-once`는 발견·실행·미러·전달 오류에 1을 반환합니다. 인자가 잘못되면 2를 반환합니다.

## 알림

`monhooks.json`의 `notifier`에 다음 중 하나를 둡니다.

- `{"type":"file","path":"logs/notifications.jsonl","cooldown_minutes":10}`은 전달할 사건을 JSON 한 줄로 기록합니다.
- `{"type":"command","argv":["send-notice","desktop"],"timeout_seconds":10,"cooldown_minutes":10}`은 JSON 사건을 마지막 인자 하나로 붙여 작업 폴더에서 명령을 실행합니다. 종료 코드 0이 전달 성공입니다.
- `{"type":"noop"}`은 시험용이며 기본값입니다.

알림 종류는 `complete`, `warning`, `failure`, `decision`입니다. 조용한 완료는 기록만 갱신하고, 메시지 있는 완료는 알림으로 전달합니다. `notify_failure`는 실패·시간 초과·오래된 성공 기록의 경고를 제어합니다. 알림이 켜진 모듈 둘 이상이 같은 회차에 시간 초과되면 `host saturated?` 한 통에 이름을 모읍니다.

한 번 보내거나 모아 둔 모듈·종류·키의 조합은 유예 시간 동안 반복 전달을 억제합니다. 기본으로 한 발신원에서 600초에 경고와 실패를 세 통까지 보내고, 그 다음 서로 다른 건은 수를 셉니다. 창이 닫힌 뒤 다음 회차에 새 경고가 없어도 `burst-summary`로 건수를 보냅니다. 전송에 실패한 요약은 다시 시도합니다. `burst_limit`과 `burst_window_seconds`를 조정할 수 있고 한도를 0으로 두면 묶지 않습니다. 코어와 워치독은 같은 설정의 어댑터와 사건 형식을 쓰며 각자 몰림 창을 관리합니다.

## 워치독과 예약

공개판 폴더에서 `python -B watchdog.py --root examples`로 코어를 감시합니다. 순서대로 종료하려면 워치독에 인터럽트를 보냅니다. 작업 폴더당 워치독 하나를 쓰고, 심박 만료 시간은 코어 간격보다 길게 둡니다.

Windows에서 창 없이 띄우려면 `pythonw -B watchdog.py --root examples`를 사용합니다. 로그온 자동 실행은 Windows 작업 스케줄러에서 프로그램에 `pythonw.exe`, 인수에 `-B watchdog.py --root examples`, 시작 위치에 공개판 폴더를 넣고 로그온 때 실행하도록 설정합니다. 작업의 **숨김**도 선택할 수 있습니다. 이 방법은 별도 스크립트 호스트에 의존하지 않습니다.

현재 사용자의 crontab에 `MONHOOKS_CHECKOUT`을 공개판 폴더로 설정하고 다음 항목을 넣을 수 있습니다.

```cron
# monhooks: monhooks-daemon
@reboot cd "$MONHOOKS_CHECKOUT" && exec python3 -B watchdog.py --root examples
```

## 설계 메모

- 다른 작업이 CPU를 다 쓰면 낮은 우선순위 모듈들이 같은 회차에 시간 초과될 수 있습니다.  
  작업 설정의 `"priority":"below_normal"`은 코어와 자식의 우선순위를 낮춥니다. 기본은 꺼짐입니다. 묶음 경고가 나오면 CPU를 쓰는 작업을 먼저 확인합니다.
- 코어가 종료된 뒤 자손이 남아 자원을 계속 쓸 수 있습니다.  
  Windows는 실행 전에 Job Object에 연결하고 핸들이 닫힐 때 정리합니다. POSIX에서는 감시 프로세스가 코어 연결 종료를 감지해 자식 프로세스 그룹을 정리합니다. 격리 설정에 실패하면 해당 회차에 한 줄을 기록하고 `status`에 `isolation.mode: none`을 표시합니다.
- 창 없이 띄운 코어도 콘솔 명령을 실행하면 창을 띄울 수 있습니다.  
  Windows의 자식 기동은 콘솔 창을 만들지 않는 플래그를 사용합니다.
- 비교 목록에서 사라진 모듈을 곧바로 빼면 두 번째 회차에 경보를 보낼 수 없습니다.  
  이전 활성 모듈을 유지하고, 유예 한 회차 뒤에도 없거나 선언이 깨져 있으면 경고합니다.
- 코어가 죽어도 마지막 심박 파일은 새것으로 남을 수 있습니다.  
  독립 워치독은 직접 띄운 자식의 종료와 그 실행의 심박을 함께 확인합니다. 기동 유예, 재시작 지연, 실행 중 심박 유예를 따로 둡니다.
- 부팅이나 로그온 직후에는 작업 성공 흔적이 아직 없을 수 있습니다.  
  대장이 이 시간의 지연을 유예하고, 부팅 시각을 읽지 못하면 미확인으로 둡니다.
- 자동 생성된 예약 이름은 바뀌며, 훅의 조건 변경은 유령 항목 한 쌍을 만들 수 있습니다.  
  대장은 사유 있는 이름 제외와 이벤트·조건·대상 세 칸 대조를 지원합니다.
- 다른 파일 독자가 상태 갱신을 잠시 막을 수 있습니다.  
  코어는 원자적 갱신을 다시 시도하고 반복 거절 뒤에는 쓰기 누락을 기록하고 계속 실행합니다.

## 한계

- 모듈과 알림 명령은 현재 계정 권한으로 실행합니다. POSIX에서 자손이 새 세션을 열면 그룹 정리를 벗어날 수 있습니다. 알림 경로에 장애가 있어도 워치독의 재시작은 독립적으로 동작합니다. 워치독 자체를 다시 띄우려면 별도 예약기나 프로세스 관리자가 필요합니다.
- 자식 출력은 명령이 끝날 때까지 임시 디스크 공간을 씁니다. 큰 사건 한 줄은 로그 회전 크기를 넘을 수 있습니다. 워치독 로그, 워치독이 받는 코어 출력, 파일 알림은 별도로 관리합니다.
- 호스트 시각과 가동 시간의 영향을 받습니다. 느린 모듈은 회차를 늘리고, 현지 시각 변경은 일일 작업의 관측 시점에 영향을 줄 수 있습니다.
- 예약작업 조회 범위는 현재 계정과 설정에 따라 달라집니다. 외부 서비스 목록 폴더를 지정하지 않으면 파일 증거만 확인합니다. 파일 증거는 실제 작업 성공을 나타내야 합니다.
- 실행 중인 패키지 파일의 교체는 운영자가 수행합니다. 코어 자체 갱신 기능은 제공하지 않습니다.

## 호환성

- Claude Code에서 만들고 사용한 도구에서 파생했습니다.
- Python 기본 제공 라이브러리와 로컬 설정·파일로 동작합니다. 자동 시험 워크플로는 Windows와 Linux에서 Python 3.9~3.13을 대상으로 합니다.
- 특정 에이전트 도구용 훅과 어댑터는 공개판의 범위 밖입니다.

## 관련 작업

OpenClaw의 cron 스케줄러는 지정 시각에 에이전트 작업을 실행합니다. Monhooks는 명령과 함수를 실행하고 대장의 기대 작업을 실물과 성공 흔적에 대조합니다. [OpenClaw 스케줄러](https://github.com/openclaw/openclaw/blob/611f8865206947dd30706071e987fb835e37ead9/docs/automation/cron-jobs.md)

파일 조건 구독은 이 틀에 걸 수 있는 모듈의 한 예입니다. [wakesub](https://github.com/T7H7N/wakesub)

## 의견 남기기

써 보셨다면 잘 된 점과 걸린 점을 [Discussions](https://github.com/T7H7N/monhooks/discussions)에 남겨 주세요. 버그는 [Issues](https://github.com/T7H7N/monhooks/issues)로 알려 주세요.

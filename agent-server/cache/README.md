# 에이전트 결과 캐시

SQLite 기반 에이전트 결과 영구 저장소

## 구조

```
cache/
├── __init__.py          # 모듈 export
├── sqlite_cache.py      # SQLite 캐시 구현
└── agent_results.db     # 실제 데이터베이스 (gitignore)
```

## 스키마

### agent_results 테이블

| 컬럼 | 타입 | 설명 |
|------|------|------|
| id | INTEGER | PK (auto increment) |
| repo | TEXT | 저장소 (`owner/repo`, 이슈 번호는 저장소마다 겹쳐서 함께 구분) |
| issue_number | INTEGER | 이슈 번호 |
| stage | TEXT | 단계 (`kickoff`, `development` 등. 옛 기록에는 `planning`·`design`·`deploy`가 남아 있을 수 있음) |
| status | TEXT | 상태 (success, error, timeout) |
| output | TEXT | 결과 JSON |
| duration_ms | INTEGER | 실행 시간 (ms) |
| timestamp | TEXT | 저장 시각 (ISO8601, UTC) |

`(repo, issue_number, stage)`가 같으면 덮어씁니다.

## 사용 예시

```python
from cache import get_cache, AgentResult

cache = get_cache()

# 결과 저장
result = AgentResult(
    repo='owner/repo',
    issue_number=1,
    stage='development',
    status='success',
    output={'pr_number': 123, 'branch': 'feat/issue-1'},
    duration_ms=5000
)
cache.save(result)

# 결과 조회
data = cache.get(1, 'development', repo='owner/repo')
print(data['output']['pr_number'])

# 이슈별 모든 결과
all_results = cache.get_by_issue(1, repo='owner/repo')
```

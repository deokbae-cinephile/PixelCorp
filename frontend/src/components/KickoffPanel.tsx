import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type PendingQuestion } from '../services/api';
import { issueRef, KICKOFF_ANCHOR } from '../services/format';

// 입력값·처리 중 상태의 키: 이슈 번호는 저장소마다 겹치므로 저장소까지 붙인다
const keyOf = (q: PendingQuestion) => `${q.repo}#${q.issue_number}`;
// "직접 입력"을 고른 상태 (보기 번호 대신 쓴다)
const CUSTOM = -1;
// 놓친 알림·실패한 조회를 메우려고 다시 읽는 주기, 답한 뒤 안내를 보여 두는 시간
const POLL_MS = 30_000;
const MESSAGE_MS = 5_000;
// 직접 입력의 최대 글자 수 (서버도 같은 길이로 자른다)
const MAX_ANSWER_CHARS = 500;

interface KickoffPanelProps {
  /** 이슈 이름을 누르면 보드의 그 카드로 이동한다 */
  onOpenIssue: (repo: string, id: number) => void;
}

/** 착수 질문: 개발자가 개발 전에 물은 객관식 질문에 대표가 보기를 골라 답하는 패널 (기다리는 질문이 없으면 표시하지 않음) */
export function KickoffPanel({ onOpenIssue }: KickoffPanelProps) {
  const [pending, setPending] = useState<PendingQuestion[]>([]);
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  // 답을 보내는 중인 이슈 (중복 클릭 방지)
  const [busy, setBusy] = useState<string | null>(null);
  // 이슈별·질문별로 고른 보기 번호 (CUSTOM이면 직접 입력). 고르지 않았으면 개발자 추천을 쓴다
  const [choices, setChoices] = useState<Record<string, number[]>>({});
  // 이슈별·질문별 직접 입력 글
  const [customs, setCustoms] = useState<Record<string, string[]>>({});
  // 직접 입력을 골라 놓고 비워 둔 질문 (이슈 키 → 질문 순서). 그 칸에 오류를 보이고 초점을 옮긴다
  const [invalid, setInvalid] = useState<{ key: string; index: number } | null>(null);
  const customRefs = useRef<Record<string, HTMLInputElement | null>>({});

  const load = useCallback(async () => {
    try {
      return await api.getKickoffQuestions();
    } catch (error) {
      console.error('착수 질문 로딩 실패:', error);
      return null;
    }
  }, []);

  useEffect(() => {
    // 언마운트 뒤에 상태를 바꾸지 않도록 취소 플래그를 둔다
    let cancelled = false;
    const refresh = async () => {
      const list = await load();
      if (!cancelled && list) setPending(list);
    };
    void refresh();
    const timer = setInterval(refresh, POLL_MS);
    // 개발자가 질문했거나 다른 화면에서 답했을 때(질문·단계 알림), 화면 전체를 다시 읽을 때(refresh) 바로 읽는다
    const onMessage = (event: Event) => {
      const type = event instanceof CustomEvent && typeof event.detail?.type === 'string' ? event.detail.type : '';
      if (type === 'question_updated' || type === 'issue_updated' || type === 'refresh') void refresh();
    };
    window.addEventListener('ws-message', onMessage);
    return () => {
      cancelled = true;
      clearInterval(timer);
      window.removeEventListener('ws-message', onMessage);
    };
  }, [load]);

  // 답한 뒤의 안내는 잠깐만 보인다 (남겨 두면 기다리는 질문이 없는데도 패널이 계속 보인다). 다시 보내야 하는 오류는 남긴다
  useEffect(() => {
    if (message?.type !== 'success') return;
    const timer = setTimeout(() => setMessage(null), MESSAGE_MS);
    return () => clearTimeout(timer);
  }, [message]);

  const choiceOf = (item: PendingQuestion, index: number) => choices[keyOf(item)]?.[index] ?? item.questions[index].recommended;

  const choose = (item: PendingQuestion, index: number, value: number) => {
    setChoices(prev => {
      const next = [...(prev[keyOf(item)] ?? item.questions.map(q => q.recommended))];
      next[index] = value;
      return { ...prev, [keyOf(item)]: next };
    });
    setInvalid(null);
  };

  const submit = async (item: PendingQuestion) => {
    const key = keyOf(item);
    const answers = item.questions.map((q, i) => {
      const picked = choiceOf(item, i);
      return picked === CUSTOM ? (customs[key]?.[i] ?? '').trim() : q.options[picked];
    });
    // 직접 입력을 골랐는데 비어 있으면 보내지 않고 그 칸으로 초점을 옮긴다
    const empty = answers.findIndex(a => !a);
    if (empty >= 0) {
      setInvalid({ key, index: empty });
      customRefs.current[`${key}:${empty}`]?.focus();
      return;
    }
    setBusy(key);
    try {
      await api.answerKickoff(item.repo, item.issue_number, answers);
      setMessage({ type: 'success', text: `${issueRef(item.repo, item.issue_number)}에 답했습니다. 개발자가 답을 반영해 개발을 시작합니다.` });
      const list = await load();
      if (list) setPending(list);
    } catch (error) {
      console.error('착수 답변 실패:', error);
      // 다른 화면에서 이미 답했거나 카드를 옮겨 거둔 질문이면 목록에서 사라진다: 다시 보내라고 하지 않는다
      const list = await load();
      if (list) setPending(list);
      const gone = list !== null && !list.some(q => keyOf(q) === key);
      setMessage(
        gone
          ? { type: 'success', text: `${issueRef(item.repo, item.issue_number)}의 질문은 이미 답했거나 거둔 질문입니다.` }
          : { type: 'error', text: '답을 보내지 못했습니다. 다시 시도해 주세요.' }
      );
    } finally {
      setBusy(null);
    }
  };

  if (pending.length === 0 && !message) return null;

  return (
    <section id={KICKOFF_ANCHOR} tabIndex={-1} className="px-4 sm:px-6 lg:px-8" aria-label="착수 질문">
      {/* 모바일은 테두리 안 여백을 줄인다: 테두리가 세 겹 겹쳐 보기 칸이 좁아졌다 (test-4) */}
      <div className="border-2 border-crt-line p-3 sm:p-4">
        {/* 0은 현황판처럼 - 로 보인다 (대표 요청) */}
        <h2 className="text-base font-semibold">착수 질문 ({pending.length || '-'})</h2>
        {pending.length > 0 && (
          <p className="mt-1 mb-4 text-sm text-crt-dim">개발자가 개발 전에 확인할 것을 물었습니다. 고른 답은 그대로 개발에 반영됩니다.</p>
        )}
        <ul className="space-y-6">
          {pending.map(item => {
            const key = keyOf(item);
            return (
              // 모바일은 이슈 묶음 테두리 대신 위쪽 선으로만 나눈다 (겹 테두리를 줄여 글이 들어갈 폭을 늘림)
              <li key={key} className="border-t border-crt-line pt-4 sm:border sm:p-4">
                <form
                  onSubmit={e => {
                    e.preventDefault();
                    void submit(item);
                  }}
                  className="space-y-4"
                >
                  <button
                    type="button"
                    onClick={() => onOpenIssue(item.repo, item.issue_number)}
                    className="min-h-[24px] text-sm underline"
                  >
                    이슈 {issueRef(item.repo, item.issue_number)}
                  </button>
                  {item.questions.map((q, i) => {
                    const picked = choiceOf(item, i);
                    const group = `${key}:${i}`;
                    const bad = invalid?.key === key && invalid.index === i;
                    // fieldset은 기본으로 내용보다 좁아지지 않아(min-content), 휴대폰에서 글자를 크게 하면 화면 밖으로 넘쳤다: 폭을 부모에 맞춘다
                    return (
                      <fieldset key={q.question} className="min-w-0 space-y-1">
                        <legend className="mb-2 text-sm leading-relaxed">
                          {i + 1}. {q.question}
                        </legend>
                        {/* 추천 보기를 맨 앞에 보인다 (고른 값은 원래 보기 번호 그대로) */}
                        {q.options.map((option, n) => ({ option, n })).sort((a, b) => Number(b.n === q.recommended) - Number(a.n === q.recommended)).map(({ option, n }) => (
                          <label key={option} className="flex min-h-[44px] cursor-pointer items-center gap-3 border border-crt-line px-3 py-2 text-sm has-[:checked]:border-crt-fg has-[:checked]:bg-crt-fg/20">
                            <input
                              type="radio"
                              name={group}
                              checked={picked === n}
                              onChange={() => choose(item, i, n)}
                              className="accent-current"
                            />
                            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{option}</span>
                            {n === q.recommended && <span className="shrink-0 border border-crt-line px-1 text-xs text-crt-dim">추천</span>}
                          </label>
                        ))}
                        {/* 좁은 화면에서는 입력 칸을 다음 줄 전체 폭으로 내린다 (한 줄에 두면 칸이 너무 좁아졌다) */}
                        <label className="flex min-h-[44px] cursor-pointer flex-wrap items-center gap-x-3 gap-y-2 border border-crt-line px-3 py-2 text-sm has-[:checked]:border-crt-fg has-[:checked]:bg-crt-fg/20">
                          <input
                            type="radio"
                            name={group}
                            checked={picked === CUSTOM}
                            onChange={() => choose(item, i, CUSTOM)}
                            className="accent-current"
                          />
                          <span className="shrink-0">직접 입력</span>
                          <input
                            type="text"
                            ref={el => {
                              customRefs.current[group] = el;
                            }}
                            aria-label={`${q.question} 직접 입력`}
                            aria-invalid={bad || undefined}
                            aria-describedby={bad ? `${group}-error` : undefined}
                            maxLength={MAX_ANSWER_CHARS}
                            value={customs[key]?.[i] ?? ''}
                            // 글을 적으려고 칸에 들어오면 직접 입력을 고른 것으로 본다 (이미 골랐으면 오류 안내를 지우지 않게 그대로 둔다)
                            onFocus={() => picked !== CUSTOM && choose(item, i, CUSTOM)}
                            onChange={e => {
                              const text = e.target.value;
                              setCustoms(prev => {
                                const next = [...(prev[key] ?? [])];
                                next[i] = text;
                                return { ...prev, [key]: next };
                              });
                              setInvalid(null);
                            }}
                            className="min-w-0 basis-full border-b-2 border-crt-line bg-transparent px-1 py-1 sm:basis-auto sm:flex-1"
                          />
                        </label>
                        {bad && (
                          <p id={`${group}-error`} role="alert" className="text-sm">
                            직접 입력한 답이 비어 있습니다. 답을 적거나 보기를 골라 주세요.
                          </p>
                        )}
                      </fieldset>
                    );
                  })}
                  <button
                    type="submit"
                    disabled={busy === key}
                    className="min-h-[44px] border-2 border-crt-line bg-crt-fg/20 px-4 py-1 hover:bg-crt-fg/30 disabled:opacity-50"
                  >
                    {busy === key ? '보내는 중...' : '답변 보내기'}
                  </button>
                </form>
              </li>
            );
          })}
        </ul>
        {message && (
          <p role={message.type === 'error' ? 'alert' : 'status'} className="mt-2 text-sm">
            {message.text}
          </p>
        )}
      </div>
    </section>
  );
}

import { useEffect, useRef, useState } from 'react';
import { useModalFocus } from '../hooks/useModalFocus';
import { api, type AgentRole, type AgentSettings } from '../services/api';

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

// 에이전트는 개발자 하나다 (2026-12-23 대표 결정)
const ROLES: Array<{ id: AgentRole; label: string }> = [{ id: 'developer', label: '개발자' }];

const inputClass = 'w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg';
type Picks = Record<AgentRole, { model: string; preset: string }>;

interface PickSelectProps {
  id: string;
  value: string;
  /** 고를 수 있는 값 (지금 값이 없으면 맨 앞에 넣어 그대로 남긴다: 지운 모델·preset도 고른 값이 사라지지 않게) */
  options: string[];
  /** 목록에 없는 값일 때 어떻게 되는지 알리는 글 (목록을 읽지 못했으면 없음) */
  missingNote?: string;
  onChange: (value: string) => void;
}

/** 목록에서만 고르는 셀렉트: 기본 화살표는 테두리에 붙어 보여 끄고, 안쪽 여백을 둔 화살표를 직접 그린다 */
function PickSelect({ id, value, options, missingNote, onChange }: PickSelectProps) {
  const missing = Boolean(missingNote && value && !options.includes(value));
  return (
    <>
      <div className="relative">
        <select id={id} value={value} aria-describedby={missing ? `${id}-note` : undefined} onChange={e => onChange(e.target.value)} className={`${inputClass} appearance-none pr-10`}>
          {[...new Set([value, ...options])].filter(Boolean).map(option => (
            <option key={option} value={option}>
              {missing && option === value ? `${option} (목록에 없음)` : option}
            </option>
          ))}
        </select>
        {/* 누르면 셀렉트가 열리게 화살표는 클릭을 통과시킨다 */}
        <svg className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-crt-fg" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M3 6l5 5 5-5" />
        </svg>
      </div>
      {missing && <p id={`${id}-note`} className="mt-1 text-xs text-crt-dim">{missingNote}</p>}
    </>
  );
}

/** 설정 창: 개발자의 로컬 모델과 preset을 LM Studio 목록에서 고른다 (v4.0.0) */
export function SettingsModal({ isOpen, onClose }: SettingsModalProps) {
  // 닫으면 통째로 사라진다: 다시 열 때 앞 값·앞 안내가 남아 있다가 늦게 온 응답에 바뀌지 않게
  return isOpen ? <SettingsDialog onClose={onClose} /> : null;
}

function SettingsDialog({ onClose }: Pick<SettingsModalProps, 'onClose'>) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(true, dialogRef, onClose);
  const [data, setData] = useState<AgentSettings | null>(null);
  const [picks, setPicks] = useState<Picks | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [message, setMessage] = useState<{ role: 'status' | 'alert'; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  // 열 때마다 새로 읽는다: LM Studio에서 새로 받은 모델·만든 preset이 바로 보이게
  useEffect(() => {
    let cancelled = false;
    api
      .getSettings()
      .then(result => {
        if (cancelled) return;
        setData(result);
        setPicks(result.roles);
      })
      .catch(() => !cancelled && setLoadError('설정을 불러오지 못했습니다. 서버가 켜져 있는지 확인해 주세요.'));
    return () => {
      cancelled = true;
    };
  }, []);

  const set = (role: AgentRole, key: 'model' | 'preset', value: string) =>
    setPicks(prev => (prev ? { ...prev, [role]: { ...prev[role], [key]: value } } : prev));

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!picks) return;
    setSaving(true);
    setMessage(null);
    try {
      const result = await api.saveSettings(picks);
      setData(result);
      setPicks(result.roles);
      setMessage({ role: 'status', text: '저장했습니다. 다음 작업부터 바뀐 모델을 씁니다.' });
    } catch {
      setMessage({ role: 'alert', text: '저장하지 못했습니다. 다시 시도해 주세요.' });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div ref={dialogRef} className="fixed inset-0 z-50 flex items-center justify-center" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div className="absolute inset-0 bg-black/85" onClick={onClose} aria-hidden="true" />
      <div className="relative w-full max-w-lg mx-4 max-h-[90vh] overflow-y-auto border-2 border-crt-line bg-screen shadow-lg">
        <div className="flex items-center justify-between px-4 py-2 border-b-2 border-crt-line">
          <h2 id="settings-title" className="text-lg font-semibold text-crt-fg">
            설정
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="flex items-center justify-center w-8 h-8 text-crt-dim hover:text-crt-fg transition-colors"
            aria-label="닫기"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <line x1="4" y1="4" x2="12" y2="12" />
              <line x1="12" y1="4" x2="4" y2="12" />
            </svg>
          </button>
        </div>

        {loadError ? (
          <p role="alert" className="p-4 text-sm text-crt-fg">
            {loadError}
          </p>
        ) : !data || !picks ? (
          <p role="status" className="p-4 text-sm text-crt-dim animate-pulse">
            불러오는 중...
          </p>
        ) : (
          <form onSubmit={save} className="p-4 space-y-4">
            {data.models.length === 0 && (
              <p className="text-xs text-crt-dim">LM Studio가 꺼져 있어 모델 목록을 읽지 못했습니다. LM Studio를 켠 뒤 설정을 다시 열면 설치된 모델이 보입니다.</p>
            )}
            {/* 저장하는 동안은 잠근다: 그 사이 고른 값을 저장 응답이 되돌리지 않게 */}
            {ROLES.map(role => (
              <fieldset key={role.id} disabled={saving} className="border-2 border-crt-line p-3 space-y-3">
                <legend className="px-1 text-sm text-crt-fg">{role.label}</legend>
                <div>
                  <label htmlFor={`settings-${role.id}-model`} className="block text-sm text-crt-dim mb-1">
                    로컬 LLM 모델
                  </label>
                  {/* LM Studio에 설치된 모델만 고른다 (글자로 적지 않는다, 대표 요청) */}
                  <PickSelect id={`settings-${role.id}-model`} value={picks[role.id].model} options={data.models} missingNote={data.models.length > 0 ? 'LM Studio에 없는 모델입니다. 목록에서 다시 골라 주세요.' : undefined} onChange={v => set(role.id, 'model', v)} />
                </div>
                <div>
                  <label htmlFor={`settings-${role.id}-preset`} className="block text-sm text-crt-dim mb-1">
                    Preset
                  </label>
                  <PickSelect id={`settings-${role.id}-preset`} value={picks[role.id].preset} options={data.presets} missingNote="LM Studio에 없는 preset이라 preset 없이 요청합니다. LM Studio에서 만들거나 목록에서 다시 골라 주세요." onChange={v => set(role.id, 'preset', v)} />
                </div>
              </fieldset>
            ))}
            {message && (
              <p role={message.role} className="text-sm text-crt-fg">
                {message.text}
              </p>
            )}
            <div className="flex gap-2">
              <button type="button" onClick={onClose} className="flex-1 min-h-[44px] border-2 border-crt-line text-crt-dim hover:text-crt-fg">
                닫기
              </button>
              <button type="submit" disabled={saving} className="flex-1 min-h-[44px] border-2 border-crt-line bg-crt-fg/20 text-crt-fg hover:bg-crt-fg/30 disabled:opacity-50">
                {saving ? '저장 중...' : '저장'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

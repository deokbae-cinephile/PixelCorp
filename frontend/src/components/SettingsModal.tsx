import { useEffect, useRef, useState } from 'react';
import { useModalFocus } from '../hooks/useModalFocus';
import { api, type AgentRole, type AgentSettings } from '../services/api';

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

const ROLES: Array<{ id: AgentRole; label: string }> = [
  { id: 'planner', label: '기획자' },
  { id: 'designer', label: '디자이너' },
  { id: 'developer', label: '개발자' }
];

const inputClass = 'w-full px-3 py-2 border-2 border-crt-line bg-screen text-crt-fg focus:border-crt-fg';
type Picks = Record<AgentRole, { model: string; preset: string }>;

/** 설정 창: 기획자·디자이너·개발자의 로컬 모델과 preset을 LM Studio 목록에서 고른다 (v4.0.0) */
export function SettingsModal({ isOpen, onClose }: SettingsModalProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(isOpen, dialogRef, onClose);
  const [data, setData] = useState<AgentSettings | null>(null);
  const [picks, setPicks] = useState<Picks | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // 열 때마다 새로 읽는다: LM Studio에서 새로 받은 모델·만든 preset이 바로 보이게
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    api
      .getSettings()
      .then(result => {
        if (cancelled) return;
        setData(result);
        setPicks(result.roles);
        setMessage(null);
        setLoadError(null);
      })
      .catch(() => !cancelled && setLoadError('설정을 불러오지 못했습니다. 서버가 켜져 있는지 확인해 주세요.'));
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  if (!isOpen) return null;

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
      setMessage('저장했습니다. 다음 작업부터 바뀐 모델을 씁니다.');
    } catch {
      setMessage('저장하지 못했습니다. 다시 시도해 주세요.');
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
              <p className="text-xs text-crt-dim">LM Studio가 꺼져 있어 모델 목록을 읽지 못했습니다. 모델 이름을 직접 적을 수 있습니다.</p>
            )}
            {/* 모델 후보 (입력하면 걸러지는 검색 목록) */}
            <datalist id="settings-models">
              {data.models.map(model => (
                <option key={model} value={model} />
              ))}
            </datalist>
            {ROLES.map(role => (
              <fieldset key={role.id} className="border-2 border-crt-line p-3 space-y-3">
                <legend className="px-1 text-sm text-crt-fg">{role.label}</legend>
                <div>
                  <label htmlFor={`settings-${role.id}-model`} className="block text-sm text-crt-dim mb-1">
                    로컬 LLM 모델 (검색)
                  </label>
                  <input
                    id={`settings-${role.id}-model`}
                    type="search"
                    list="settings-models"
                    value={picks[role.id].model}
                    onChange={e => set(role.id, 'model', e.target.value)}
                    className={inputClass}
                    placeholder={data.defaults.model}
                    autoComplete="off"
                  />
                </div>
                <div>
                  <label htmlFor={`settings-${role.id}-preset`} className="block text-sm text-crt-dim mb-1">
                    Preset
                  </label>
                  {/* 기본 화살표는 테두리에 붙어 보여 끄고, 안쪽 여백을 둔 화살표를 직접 그린다 (누르면 셀렉트가 열리게 화살표는 클릭을 통과시킨다) */}
                  <div className="relative">
                    <select
                      id={`settings-${role.id}-preset`}
                      value={picks[role.id].preset}
                      onChange={e => set(role.id, 'preset', e.target.value)}
                      className={`${inputClass} appearance-none pr-10`}
                    >
                      {/* 지금 값이 목록에 없어도(지운 preset 등) 고른 값으로 남긴다 */}
                      {[...new Set([picks[role.id].preset, ...data.presets])].map(preset => (
                        <option key={preset} value={preset}>
                          {preset}
                        </option>
                      ))}
                    </select>
                    <svg className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-crt-fg" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                      <path d="M3 6l5 5 5-5" />
                    </svg>
                  </div>
                </div>
              </fieldset>
            ))}
            {message && (
              <p role="status" className="text-sm text-crt-fg">
                {message}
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

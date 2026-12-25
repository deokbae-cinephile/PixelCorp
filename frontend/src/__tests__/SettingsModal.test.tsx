import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SettingsModal } from '../components/SettingsModal';
import { api } from '../services/api';

vi.mock('../services/api', () => ({
  api: { getSettings: vi.fn(), saveSettings: vi.fn() }
}));

const role = { model: 'qwen4-35b-a3b-mlx', preset: 'Qwen4 35B A3B' };
const settings = {
  roles: { developer: role },
  models: ['qwen4-35b-a3b-mlx', 'gemma-4-27b'],
  presets: ['Qwen4 35B A3B', 'Gemma'],
  defaults: role
};

describe('SettingsModal', () => {
  beforeEach(() => {
    vi.mocked(api.getSettings).mockResolvedValue(settings);
    vi.mocked(api.saveSettings).mockResolvedValue(settings);
  });

  it('역할은 개발자 하나이고, 모델은 글자를 치지 않고 LM Studio에 설치된 목록에서만 고른다', async () => {
    render(<SettingsModal isOpen onClose={() => {}} />);
    const developer = await screen.findByRole('group', { name: '개발자' });
    expect(screen.getAllByRole('group')).toHaveLength(1);
    const model = within(developer).getByRole('combobox', { name: '로컬 LLM 모델' });
    expect(within(model).getAllByRole('option').map(o => o.textContent)).toEqual(['qwen4-35b-a3b-mlx', 'gemma-4-27b']);
    // 글자를 치는 검색 칸은 없다
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
  });

  it('고른 모델을 저장한다', async () => {
    const user = userEvent.setup();
    render(<SettingsModal isOpen onClose={() => {}} />);
    const developer = await screen.findByRole('group', { name: '개발자' });
    await user.selectOptions(within(developer).getByRole('combobox', { name: '로컬 LLM 모델' }), 'gemma-4-27b');
    await user.click(screen.getByRole('button', { name: '저장' }));
    expect(api.saveSettings).toHaveBeenCalledWith(expect.objectContaining({ developer: { model: 'gemma-4-27b', preset: 'Qwen4 35B A3B' } }));
  });

  it('저장하는 동안은 다른 값을 고를 수 없다 (저장 응답이 새로 고른 값을 되돌렸다)', async () => {
    let finish: (v: typeof settings) => void = () => {};
    vi.mocked(api.saveSettings).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    render(<SettingsModal isOpen onClose={() => {}} />);
    await userEvent.setup().click(await screen.findByRole('button', { name: '저장' }));
    expect(screen.getByRole('combobox', { name: '로컬 LLM 모델' })).toBeDisabled();
    finish(settings);
    expect(await screen.findByText(/저장했습니다/)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: '로컬 LLM 모델' })).toBeEnabled();
  });

  it('LM Studio가 꺼져 목록이 없으면 지금 값만 보이고 켠 뒤 다시 열라고 알린다', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ ...settings, models: [] });
    render(<SettingsModal isOpen onClose={() => {}} />);
    const developer = await screen.findByRole('group', { name: '개발자' });
    expect(within(within(developer).getByRole('combobox', { name: '로컬 LLM 모델' })).getAllByRole('option').map(o => o.textContent)).toEqual(['qwen4-35b-a3b-mlx']);
    expect(screen.getByText(/LM Studio를 켠 뒤 설정을 다시 열면/)).toBeInTheDocument();
  });

  it('다시 열면 새 값을 받을 때까지 앞 값과 앞 안내를 보이지 않는다 (그사이 고른 값이 되돌아갔다)', async () => {
    vi.mocked(api.saveSettings).mockRejectedValueOnce(new Error('500'));
    const { rerender } = render(<SettingsModal isOpen onClose={() => {}} />);
    await userEvent.setup().click(await screen.findByRole('button', { name: '저장' }));
    // 저장 실패는 바로 읽히게 알린다
    expect(await screen.findByRole('alert')).toHaveTextContent('저장하지 못했습니다');
    rerender(<SettingsModal isOpen={false} onClose={() => {}} />);
    rerender(<SettingsModal isOpen onClose={() => {}} />);
    expect(screen.getByRole('status')).toHaveTextContent('불러오는 중');
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(await screen.findAllByRole('combobox')).toHaveLength(2);
    expect(screen.queryByText(/저장하지 못했습니다/)).not.toBeInTheDocument();
  });

  it('LM Studio 목록에 없는 모델·preset은 없다고 표시하고 어떻게 되는지 알린다', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ ...settings, roles: { developer: { model: '지운-모델', preset: '지운 preset' } } });
    render(<SettingsModal isOpen onClose={() => {}} />);
    const model = await screen.findByRole('combobox', { name: '로컬 LLM 모델' });
    expect(within(model).getByRole('option', { name: '지운-모델 (목록에 없음)' })).toBeInTheDocument();
    expect(model).toHaveAccessibleDescription(/LM Studio에 없는 모델/);
    expect(screen.getByRole('combobox', { name: 'Preset' })).toHaveAccessibleDescription(/preset 없이 요청합니다/);
  });
});

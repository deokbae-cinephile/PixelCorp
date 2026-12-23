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

  it('LM Studio가 꺼져 목록이 없으면 지금 값만 보이고 켠 뒤 다시 열라고 알린다', async () => {
    vi.mocked(api.getSettings).mockResolvedValue({ ...settings, models: [] });
    render(<SettingsModal isOpen onClose={() => {}} />);
    const developer = await screen.findByRole('group', { name: '개발자' });
    expect(within(within(developer).getByRole('combobox', { name: '로컬 LLM 모델' })).getAllByRole('option').map(o => o.textContent)).toEqual(['qwen4-35b-a3b-mlx']);
    expect(screen.getByText(/LM Studio를 켠 뒤 설정을 다시 열면/)).toBeInTheDocument();
  });
});

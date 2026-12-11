/* 密码规则的展示判断，纯函数便于测试；校验与提交逻辑不在这里。 */
function passwordRuleState(current, next, confirmation) {
  return {
    length: next.length >= 8,
    match: next.length > 0 && next === confirmation,
    different: next.length > 0 && next !== current,
  };
}

document.addEventListener('DOMContentLoaded', () => {
  const logout = document.querySelector('#logoutButton');
  if (logout) {
    logout.addEventListener('click', async () => {
      logout.disabled = true;
      try {
        await api('/api/auth/logout', {method: 'POST'});
        window.location.assign('/login');
      } catch (error) {
        toast(error.message);
        logout.disabled = false;
      }
    });
  }

  const form = document.querySelector('#accountPasswordForm');
  if (!form) return;

  const feedback = document.querySelector('#accountPasswordFeedback');
  const submit = document.querySelector('#saveAccountPassword');
  const currentInput = document.querySelector('#currentPassword');
  const newInput = document.querySelector('#newPassword');
  const confirmInput = document.querySelector('#confirmPassword');

  /* 只做提示：提交校验与接口调用保持原样。 */
  const ruleItems = {
    length: document.querySelector('#pwRuleLength'),
    match: document.querySelector('#pwRuleMatch'),
    different: document.querySelector('#pwRuleDifferent'),
  };
  function renderPasswordRules() {
    const current = currentInput ? currentInput.value : '';
    const next = newInput ? newInput.value : '';
    const confirmation = confirmInput ? confirmInput.value : '';
    const marks = passwordRuleState(current, next, confirmation);
    for (const [key, item] of Object.entries(ruleItems)) {
      if (item) item.classList.toggle('ok', marks[key]);
    }
  }
  for (const input of [currentInput, newInput, confirmInput]) {
    if (input) input.addEventListener('input', renderPasswordRules);
  }
  renderPasswordRules();

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;

    const currentPassword = currentInput.value;
    const newPassword = newInput.value;
    const confirmPassword = confirmInput.value;
    feedback.className = 'st-feedback';

    if (newPassword !== confirmPassword) {
      feedback.textContent = '两次输入的新密码不一致。';
      feedback.classList.add('error');
      document.querySelector('#confirmPassword').focus();
      return;
    }
    if (currentPassword === newPassword) {
      feedback.textContent = '新密码需要与当前密码不同。';
      feedback.classList.add('error');
      document.querySelector('#newPassword').focus();
      return;
    }

    submit.disabled = true;
    feedback.textContent = '正在更新密码…';
    try {
      const result = await api('/api/auth/password', {
        method: 'PUT',
        body: JSON.stringify({current_password: currentPassword, new_password: newPassword}),
      });
      feedback.textContent = result.message;
      feedback.classList.add('success');
      form.reset();
      window.setTimeout(() => window.location.assign('/login'), 900);
    } catch (error) {
      feedback.textContent = error.message;
      feedback.classList.add('error');
    } finally {
      submit.disabled = false;
    }
  });
});

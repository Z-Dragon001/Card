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

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;

    const currentPassword = document.querySelector('#currentPassword').value;
    const newPassword = document.querySelector('#newPassword').value;
    const confirmPassword = document.querySelector('#confirmPassword').value;
    feedback.className = 'integration-feedback';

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

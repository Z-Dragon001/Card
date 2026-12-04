document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('#loginForm');
  const username = document.querySelector('#username');
  const password = document.querySelector('#password');
  const feedback = document.querySelector('#loginFeedback');
  const submit = document.querySelector('#loginSubmit');

  form.addEventListener('submit', async event => {
    event.preventDefault();
    feedback.textContent = '';
    feedback.className = 'login-feedback';
    if (!username.value.trim() || !password.value) {
      feedback.textContent = '请输入账号和密码。';
      feedback.classList.add('error');
      return;
    }

    submit.disabled = true;
    submit.textContent = '正在登录…';
    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username: username.value.trim(), password: password.value}),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || '登录失败，请稍后重试。');
      window.location.assign('/');
    } catch (error) {
      feedback.textContent = error.message;
      feedback.classList.add('error');
      password.select();
    } finally {
      submit.disabled = false;
      submit.textContent = '登录';
    }
  });
});

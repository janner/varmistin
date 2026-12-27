import { findUser, signIn } from './store.js';

const form = document.querySelector('#login');
const status = document.querySelector('[aria-label="Sign in status"]');

form.addEventListener('submit', (event) => {
  event.preventDefault();
  const user = findUser(document.querySelector('#email').value);
  if (!user || user.password !== document.querySelector('#password').value) {
    status.textContent = 'Invalid credentials';
    return;
  }
  signIn(user);
  status.textContent = `Signed in as ${user.name}`;
});

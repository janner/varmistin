import { savePassword, sessionUser, signOut } from './store.js';

const user = sessionUser();
const status = document.querySelector('[aria-label="Session"]');
status.textContent = user ? 'Signed in' : 'Signed out';

document.querySelector('#change').addEventListener('click', () => {
  if (!user) return;
  savePassword(user.id, document.querySelector('#new-password').value);
  // The old session must not survive a password change (design 15 §1, bug family 7).
  signOut();
  status.textContent = 'Signed out';
});

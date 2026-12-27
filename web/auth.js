const $ = (selector) => document.querySelector(selector);
document.body.dataset.theme = localStorage.getItem("intelliassist-theme") || "light";
const form = $("#auth"),
  errorBox = $("#auth-error");
const fields = form.elements;
const storageKey = "intelliassist-auth";
let client,
  current,
  leaving = false;
export const avatar = (id) => "/web/avatars/avatar-" + String(id).padStart(2, "0") + ".webp";
const valid = (id) => Number.isInteger(id) && id >= 1 && id <= 15;

export function picker(box, selected) {
  for (let id = 1; id <= 15; id++) {
    const label = document.createElement("label"),
      radio = document.createElement("input"),
      img = new Image();
    radio.type = "radio";
    radio.name = "avatar";
    radio.value = id;
    radio.required = true;
    radio.checked = id === selected;
    img.src = avatar(id);
    img.alt = "Avatar " + id;
    label.append(radio, img);
    box.append(label);
  }
}
function showPassword(show) {
  fields.password.type = show ? "text" : "password";
  $("#eye").setAttribute("aria-label", show ? "Hide password" : "Show password");
}
$("#eye").onclick = () => showPassword(fields.password.type === "password");

function screen() {
  const signup = location.hash === "#/signup" && !current;
  const profile = signup || !!current;
  $("#auth-title").textContent = current
    ? "Choose an avatar"
    : signup
      ? "Create account"
      : "Log in";
  $("#submit-auth").textContent = current ? "Continue" : $("#auth-title").textContent;
  $("#name-label").hidden = $("#avatars").hidden = !profile;
  $("#avatars").disabled = !profile;
  fields.display.required = profile;
  fields.display.value = current?.user_metadata.name || "";
  for (const field of [fields.email, fields.password]) {
    field.disabled = field.closest("label, #password-field").hidden = !!current;
  }
  fields.password.value = "";
  showPassword(false);
  fields.password.autocomplete = signup ? "new-password" : "current-password";
  $("#google").hidden = $("#switch").hidden = !!current;
  $("#switch").href = signup ? "#/login" : "#/signup";
  $("#switch").textContent = signup ? "Already registered? Log in" : "Create account";
}
function message(e) {
  return (
    {
      invalid_credentials: "Email or password is incorrect.",
      user_already_exists: "Email already registered. Log in instead.",
      email_exists: "Email already registered. Log in instead.",
      weak_password: "Choose a stronger password.",
      over_email_send_rate_limit: "Too many attempts. Try again later.",
    }[e.code] ||
    (/password/i.test(e.message)
      ? "Choose a stronger password. Use at least six characters."
      : "Sign-in failed. Check your connection and try again.")
  );
}
export const profile = () => current.user_metadata;
export async function updateProfile(data) {
  const result = await client.auth.updateUser({ data });
  if (result.error) throw result.error;
  current = result.data.user;
}
export async function logout(expired = false) {
  if (leaving) return;
  leaving = true;
  $("#evidence").close();
  document.body.hidden = true;
  if (expired) sessionStorage.setItem("expired", "1");
  try {
    await client.auth.signOut({ scope: "local" });
  } finally {
    // A network failure must not restore this account on reload.
    localStorage.removeItem(storageKey);
    history.replaceState(null, "", location.pathname + "#/login");
    location.reload();
  }
}
export async function api(url, options = {}) {
  const {
    data: { session },
  } = await client.auth.getSession();
  if (!session || session.user.id !== current.id) return logout(true);
  const response = await fetch(url, {
    ...options,
    headers: { ...options.headers, Authorization: "Bearer " + session.access_token },
  });
  if (response.status === 401) return logout(true);
  return response;
}
async function enter(user) {
  current = user;
  if (!valid(user?.user_metadata.avatar_id)) {
    screen();
    return;
  }
  window.onhashchange = null;
  if (!/^#\/(documents|settings|chat(\/.*)?)$/.test(location.hash))
    history.replaceState(null, "", "#/");
  form.reset();
  document.body.classList.remove("signed-out");
  $("#logout").onclick = () => logout();
  client.auth.onAuthStateChange((event, session) => {
    if (leaving) return;
    if (event === "SIGNED_OUT") sessionStorage.setItem("expired", "1");
    if (event === "SIGNED_OUT" || (session && session.user.id !== current.id)) location.reload();
  });
  import("./app.js");
}
form.onsubmit = async (e) => {
  e.preventDefault();
  errorBox.textContent = "";
  $("#submit-auth").disabled = true;
  const data = { name: fields.display.value.trim(), avatar_id: Number(fields.avatar.value) };
  const credentials = { email: fields.email.value.trim(), password: fields.password.value };
  try {
    if (!$("#avatars").hidden && !data.name) {
      errorBox.textContent = "Enter your name.";
      return;
    }
    const result = current
      ? await client.auth.updateUser({ data })
      : location.hash === "#/signup"
        ? await client.auth.signUp({ ...credentials, options: { data } })
        : await client.auth.signInWithPassword(credentials);
    if (result.error) throw result.error;
    if (!current && !result.data.session) {
      errorBox.textContent = "Check your email before logging in.";
      return;
    }
    await enter(result.data.user);
  } catch (e) {
    errorBox.textContent = message(e);
  } finally {
    $("#submit-auth").disabled = false;
  }
};
$("#google").onclick = async () => {
  sessionStorage.setItem("google", "1");
  const { error } = await client.auth.signInWithOAuth({
    provider: "google",
    options: { redirectTo: location.origin + location.pathname },
  });
  if (error) errorBox.textContent = message(error);
};
const placeholder = $("#account .skeleton");
placeholder.hidden = ["#/login", "#/signup"].includes(location.hash);
form.hidden = !placeholder.hidden;
const loading = setTimeout(() => {
  placeholder.hidden = true;
  form.hidden = false;
  errorBox.textContent = "Sign-in is taking longer than usual. Check your connection and refresh.";
}, 10000);
try {
  picker($("#avatars"));
  screen();
  const { url, publishableKey } = await (await fetch("/api/config")).json();
  const { createClient } = await import(
    "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.99.2/+esm"
  );
  client = createClient(url, publishableKey, { auth: { flowType: "pkce", storageKey } });
  const {
    data: { session },
  } = await client.auth.getSession();
  errorBox.textContent = "";
  const cancelled =
    sessionStorage.getItem("google") ||
    location.search.includes("error=") ||
    location.hash.includes("error=");
  if (!session) {
    if (cancelled) errorBox.textContent = "Google sign-in was cancelled or failed. Try again.";
    if (sessionStorage.getItem("expired"))
      errorBox.textContent = "Your session expired. Log in again.";
    if (location.hash !== "#/signup") history.replaceState(null, "", location.pathname + "#/login");
  }
  sessionStorage.removeItem("google");
  sessionStorage.removeItem("expired");
  window.onhashchange = () => {
    errorBox.textContent = "";
    screen();
  };
  await enter(session?.user);
  $("#google").disabled = $("#submit-auth").disabled = false;
} catch {
  errorBox.textContent = "Could not load sign-in. Check your connection and refresh.";
} finally {
  clearTimeout(loading);
  placeholder.hidden = true;
  form.hidden = false;
}

// Frontend of the quiz activity. The LMS class page loads this bundle in a sandboxed iframe;
// @evo-lms/activity-sdk does the handshake and calls the school's service (activity.py).
import { createActivitySdk } from "./vendor/activity-sdk/index.js";
import config from "./config.js";

const TEXT = {
  vi: {
    loading: "Đang mở hoạt động...",
    submit: "Nộp bài",
    submitted: "Đã nộp bài.",
    score: (score, feedback) => `Điểm: ${score}${feedback ? ` (${feedback})` : ""}`,
    progress: (n) => `Đã trả lời ${n}%`,
    pending: "Chưa gửi được tới máy chủ của trường. Bài làm được giữ lại và sẽ tự gửi khi kết nối lại.",
    readOnly: "Chế độ chỉ xem: không lưu được thay đổi.",
    failed: (code) => `Không mở được hoạt động (${code}). Hãy tải lại trang hoặc báo nhà trường.`,
    refused: (code) => `Máy chủ của trường từ chối yêu cầu (${code}).`,
  },
  en: {
    loading: "Opening the activity...",
    submit: "Submit",
    submitted: "Submitted.",
    score: (score, feedback) => `Score: ${score}${feedback ? ` (${feedback})` : ""}`,
    progress: (n) => `${n}% answered`,
    pending: "The school's server did not answer. Your work is kept and is sent once it is back.",
    readOnly: "View only: changes are not saved.",
    failed: (code) => `The activity could not open (${code}). Reload the page or tell your school.`,
    refused: (code) => `The school's server refused the request (${code}).`,
  },
};

const app = document.getElementById("app");
const status = document.getElementById("status");
let text = TEXT.vi;

function say(message) {
  status.textContent = message;
}

function render(session, state) {
  const questions = state.questions ?? [];
  const answers = Array.isArray(state.answers) ? [...state.answers] : questions.map(() => null);
  app.replaceChildren();

  questions.forEach((question, index) => {
    const fieldset = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = `${index + 1}. ${question.prompt}`;
    fieldset.append(legend);
    question.choices.forEach((choice, choiceIndex) => {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "radio";
      input.name = `q${index}`;
      input.value = String(choiceIndex);
      input.checked = answers[index] === choiceIndex;
      input.disabled = session.readOnly;
      input.addEventListener("change", () => {
        answers[index] = choiceIndex;
        const progress = Math.floor((answers.filter((a) => a !== null).length * 100) / questions.length);
        // Saved in the service so a reload keeps the choices; progress that counts goes to the
        // LMS on submit.
        session.saveState({ questions, answers }, { progress }).then(
          (outcome) => say(outcome.status === "pending" ? text.pending : text.progress(progress)),
          (error) => say(text.refused(error.code)),
        );
        session.reportProgress(progress);
      });
      label.append(input, " ", choice);
      fieldset.append(label);
    });
    app.append(fieldset);
  });

  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text.submit;
  button.disabled = session.readOnly;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const outcome = await session.submit({ answers });
      if (outcome.status === "pending") {
        say(text.pending);
        return;
      }
      // The SDK already posts evo:progress and evo:complete to the page from this result.
      const { result } = outcome;
      say(result.score !== undefined ? text.score(result.score, result.feedback) : text.submitted);
    } catch (error) {
      say(text.refused(error.code));
    } finally {
      button.disabled = session.readOnly;
    }
  });
  app.append(button);
}

async function main() {
  say(text.loading);
  const sdk = createActivitySdk({
    parentOrigins: config.parentOrigins,
    serviceBaseUrl: config.serviceBaseUrl,
  });
  let session;
  try {
    session = await sdk.start();
  } catch (error) {
    say(text.failed(error.code ?? "internal_error"));
    return;
  }
  text = TEXT[session.locale?.slice(0, 2)] ?? TEXT.vi;
  document.documentElement.lang = session.locale ?? "vi";
  session.on("readonly", () => {
    for (const input of app.querySelectorAll("input, button")) input.disabled = true;
    say(text.readOnly);
  });
  render(session, session.state ?? {});
  say(session.readOnly ? text.readOnly : "");
}

main();

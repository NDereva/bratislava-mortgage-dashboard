"use strict";

const budgetBackend = (() => {
  let settingsPromise;
  let enginePromise;

  async function loadAsset(path, message) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`${message} (HTTP ${response.status}).`);
    return response;
  }

  function loadSettings() {
    return settingsPromise ??= loadAsset("settings.json", "Не удалось открыть настройки")
      .then(response => response.json());
  }

  async function startEngine() {
    const [module, source, settings] = await Promise.all([
      import("./pyodide/pyodide.mjs"),
      loadAsset("dashboard.py", "Не удалось загрузить модель бюджета").then(response => response.text()),
      loadSettings(),
    ]);
    const runtime = await module.loadPyodide({indexURL: new URL("pyodide/", document.baseURI).href});
    runtime.FS.writeFile("dashboard.py", source);
    runtime.FS.writeFile("settings.json", JSON.stringify(settings));
    runtime.runPython(`
import json
from dashboard import calculate_overrides

def calculate_budget(body):
    try:
        return json.dumps({"result": calculate_overrides(json.loads(body))}, allow_nan=False)
    except ValueError as error:
        return json.dumps({"error": str(error)})
`);
    return runtime.globals.get("calculate_budget");
  }

  return {
    loadSettings,
    async calculate(values) {
      const body = JSON.stringify(values);
      const calculate = await (enginePromise ??= startEngine().catch(error => {
        enginePromise = undefined;
        throw new Error(`Не удалось запустить расчёты в браузере. ${error.message}`);
      }));
      const payload = JSON.parse(calculate(body));
      if ("error" in payload) throw new Error(payload.error);
      return payload.result;
    },
  };
})();

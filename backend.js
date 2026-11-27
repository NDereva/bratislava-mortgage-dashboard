"use strict";

const budgetBackend = {
  async loadSettings() {
    const response = await fetch("/api/settings");
    if (!response.ok) throw new Error("Не удалось открыть настройки.");
    return response.json();
  },

  async calculate(values) {
    const response = await fetch("/api/calculate", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(values),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error);
    return payload;
  },
};

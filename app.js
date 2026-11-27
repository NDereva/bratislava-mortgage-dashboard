"use strict";

const byId = id => document.getElementById(id);
const euro = new Intl.NumberFormat("ru-RU", {style: "currency", currency: "EUR", maximumFractionDigits: 0});
const precise = new Intl.NumberFormat("ru-RU", {style: "currency", currency: "EUR"});
const number = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 4});
const yearsLabel = new Intl.NumberFormat("ru-RU", {style: "unit", unit: "year", unitDisplay: "long"});
const monthsLabel = new Intl.NumberFormat("ru-RU", {style: "unit", unit: "month", unitDisplay: "long"});
const monthName = new Intl.DateTimeFormat("ru-RU", {month: "long", year: "numeric", timeZone: "UTC"});
const dayName = new Intl.DateTimeFormat("ru-RU", {day: "numeric", month: "long", year: "numeric", timeZone: "UTC"});
const dateLabel = value => value ? dayName.format(new Date(value + "T00:00:00Z")) : "—";
const monthLabel = value => monthName.format(new Date(value + "-01T00:00:00Z"));
const monthNumber = value => Number(value.slice(0, 4)) * 12 + Number(value.slice(5, 7)) - 1;
const monthFromNumber = index => Math.floor(index / 12) + "-" + String(index % 12 + 1).padStart(2, "0");
const money = value => euro.format(Math.abs(value) < 0.5 ? 0 : value);
const signed = value => (value >= 0.5 ? "+" : "") + money(value);
const tone = value => value < -0.005 ? "negative" : "positive";

let settings, fields, values, result;
let monthIndex = null;
let mode = "flow";
let requestId = 0;
let timer;
const inputs = new Map();
const budgetExpanded = {income: true, expenses: false};
const budgetRows = () => result.baseline_timeline;

function element(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== undefined && value !== null) node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function action(label, klass, click, attrs = {}) {
  const button = element("button", {type: "button", class: klass, ...attrs}, label);
  button.addEventListener("click", click);
  return button;
}

function openInfo(title, description, rows = [], foot = null) {
  byId("info-title").textContent = title;
  const content = byId("info-content");
  content.replaceChildren(element("p", {}, description));
  if (rows.length) {
    const dl = element("dl");
    for (const [label, amount] of rows) dl.append(element("dt", {}, label), element("dd", {}, amount));
    content.append(dl);
  }
  if (foot) content.append(element("p", {}, foot));
  byId("info-dialog").showModal();
}

function sourceNode(key) {
  const source = settings.sources[key];
  return source
    ? element("a", {href: source[1], target: "_blank", rel: "noreferrer"}, source[0])
    : document.createTextNode(key);
}

function inputValue(key) {
  const spec = fields[key];
  const value = values[key];
  if (value === null) return "Не указано";
  if (spec.kind === "bool") return value ? "Да" : "Нет";
  if (spec.kind === "select") return spec.options[value];
  if (key === "birth") return monthLabel(value.slice(0, 7));
  if (spec.kind === "date") return dateLabel(value);
  if (spec.kind === "month") return monthLabel(value);
  return [number.format(value), spec.unit].filter(Boolean).join(" ");
}

function explainField(key, extra = []) {
  const spec = fields[key];
  openInfo(spec.label, spec.description, [["В параметрах", inputValue(key)], ...extra], sourceNode(spec.source));
}

const lines = {
  my_salary: "Моя зарплата", her_salary: "Зарплата девушки", maternity: "Materské",
  parental: "Rodičovský", child_allowance: "Детское пособие", tax_bonus: "Детский налоговый бонус",
  my_unemployment: "Моё пособие по безработице", her_unemployment: "Её пособие по безработице",
  birth_grant: "Пособие при рождении", tax_refund: "Разовый возврат налога",
  living: "Быт", other_debt: "Прочие долги", rent: "Аренда со счетами",
  owner_cost: "Расходы собственника", child_cost: "Расходы на ребёнка",
  child_upfront: "Разовые траты на ребёнка", car_running: "Автомобиль", mortgage: "Ипотека",
  pension: "Третий пенсионный столп", etf: "Долгосрочные ETF",
  annual_medical: "Медицина за год", annual_vacation: "Отпуск за год"
};

const livingKeys = ["groceries", "services", "transit", "leisure", "other_living", "clothing"];

function explainLine(key, amount) {
  const entry = [["За выбранный месяц", precise.format(amount)]];
  if (key === "mortgage") {
    openInfo("Ипотека", "Платёж по действующему графику за выбранный месяц. Он учитывает ставку, рефиксацию и включённое послабление.", [...entry, ["Долг после платежа", precise.format(budgetRows()[monthIndex].debt)]]);
  } else if (key === "living") {
    const components = livingKeys.filter(key => fields[key]);
    openInfo(lines[key], "Регулярные бытовые траты на двоих.", components.map(k => [fields[k].label, precise.format(values[k])]));
  } else if (key === "maternity") {
    const maternity = result.forecast_maternity;
    openInfo(lines[key], "Дневная выплата умножается на число дней с правом на пособие. Расчёт округляет месячную сумму вверх до €0,10.", [
      ...entry, ["Сумма за день", precise.format(maternity.daily)], ["Начало отпуска", dateLabel(maternity.leave_start)],
      ["Первый день без materské", dateLabel(maternity.maternity_end)], ["Возврат к работе", dateLabel(maternity.return_day)],
    ], sourceNode("mat_rule"));
  } else if (key === "parental") {
    openInfo(lines[key], "Ежемесячная родительская выплата. В модели повышенная ставка начинается в месяце окончания положительного materské. За полный месяц materské добавляется только возможная доплата до применимой ставки.", entry, sourceNode("parental"));
  } else if (key.endsWith("unemployment")) {
    const param = key.startsWith("my") ? "my_loss_dvz" : "her_loss_dvz";
    explainField(param, entry);
  } else {
    explainField(key, entry);
  }
}

function budgetGroup(key, title, total, breakdown) {
  const details = element("details");
  details.open = budgetExpanded[key];
  details.addEventListener("toggle", () => { budgetExpanded[key] = details.open; });
  details.append(element("summary", {}, title, element("strong", {}, money(total))));
  const ul = element("ul", {class: "budget-list"});
  for (const [name, amount] of Object.entries(breakdown)) {
    if (amount === 0 && !["my_salary", "her_salary", "mortgage", "living"].includes(name)) continue;
    ul.append(element("li", {class: "budget-row"},
      action(lines[name], "text-button", () => explainLine(name, amount)),
      element("span", {}, money(amount)),
    ));
  }
  details.append(ul);
  return details;
}

function purchaseCostTotal(row) {
  return Object.values(row.purchase_costs ?? {}).reduce((total, amount) => total + amount, 0);
}

function renderMonth() {
  const rows = budgetRows();
  const row = rows[monthIndex];
  byId("month-title").textContent = monthLabel(row.month);
  byId("prev-month").disabled = monthIndex === 0;
  byId("next-month").disabled = monthIndex === rows.length - 1;
  byId("month-phase").textContent = {rent: "Аренда", purchase: "Покупка и первый месяц", owner: "После покупки"}[row.housing];
  if (row.phase && row.phase !== "Оба работают") byId("month-phase").textContent += " · " + row.phase;
  if (row.month === result.baseline_refix_month) {
    byId("month-phase").textContent += " · первый платёж после фиксации";
  }
  const purchaseCosts = Object.entries(row.purchase_costs ?? {});
  const upfront = purchaseCostTotal(row);
  const cashLabel = "Деньги на конец месяца";
  const balance = action("Остаток", "text-button", () => openInfo("Свободный остаток за месяц",
    "Доходы и выплаты за вычетом всех расходов, включая аренду или ипотеку, разовые траты и включённые инвестиции.",
    [["Доходы", precise.format(row.total_in)], ["Расходы", precise.format(row.total_out)],
      ["Остаток", precise.format(row.flow)], [cashLabel, precise.format(row.cumulative)]]));
  byId("month-budget").replaceChildren(element("div", {class: "budget"},
    budgetGroup("income", "Доходы", row.total_in, row.income),
    budgetGroup("expenses", "Расходы", row.total_out - upfront, row.expenses),
    element("div", {class: "month-result " + tone(row.flow)}, balance, element("strong", {}, signed(row.flow))),
  ));
  if (row.housing === "purchase") {
    const list = element("ul", {class: "budget-list"});
    for (const [key, amount] of purchaseCosts) {
      list.append(element("li", {class: "budget-row"},
        key === "down_payment" ? "Первоначальный взнос" : fields[key].label,
        element("strong", {}, precise.format(amount))));
    }
    byId("month-budget").append(
      element("h3", {}, "Разовые расходы на покупку"),
      list,
      element("p", {class: "scenario-note"}, "Остаток сразу после сделки: " + precise.format(row.cash_after_purchase)
        + ". Аварийный резерв не списывается."),
    );
  }
  byId("month-budget").append(element("p", {class: "scenario-note"}, cashLabel + ": " + precise.format(row.cumulative)));
}

function svgNode(tag, attrs, label) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (label !== undefined) node.textContent = label;
  return node;
}

function roundStep(value) {
  const base = 10 ** Math.floor(Math.log10(value));
  return ([1, 2, 2.5, 5, 10].find(n => n >= value / base) || 10) * base;
}

function renderChart() {
  const rows = budgetRows();
  if (!rows) return;
  const opening = values.capital;
  const byMonth = mode === "flow";
  const subtitle = byMonth ? "Накопления и остаток без расходов на покупку" : "Деньги на конец месяца";
  const data = rows.map(row => byMonth ? row.flow + purchaseCostTotal(row) : row.cumulative);
  const min = Math.min(0, byMonth ? 0 : opening, ...data);
  const max = Math.max(0, byMonth ? 0 : opening, ...data);
  const step = roundStep(Math.max(1, (max - min) / 4));
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step || (lo === 0 ? step : 0);
  const width = 660, plotTop = 12, plotEnd = 213, left = 64, right = 646;
  const spacing = (right - left) / rows.length;
  const y = value => plotTop + (hi - value) / (hi - lo) * (plotEnd - plotTop);
  const x = index => left + (index + 0.5) * spacing;
  const zero = y(0);
  const svg = svgNode("svg", {viewBox: "0 0 660 246", role: "img",
    "aria-label": subtitle});
  svg.append(svgNode("rect", {class: "highlight", x: left + monthIndex * spacing,
    y: plotTop, width: spacing, height: plotEnd - plotTop}));
  for (let tick = lo; tick <= hi + step / 100; tick += step) {
    const lineY = y(tick);
    svg.append(svgNode("line", {class: tick === 0 ? "zero" : "gridline", x1: left, y1: lineY, x2: right, y2: lineY}));
    svg.append(svgNode("text", {x: left - 7, y: lineY + 4, "text-anchor": "end"}, number.format(tick)));
  }
  if (byMonth) {
    for (const [index, value] of data.entries()) {
      const barWidth = Math.min(28, spacing * 0.78);
      svg.append(svgNode("rect", {class: (value < 0 ? "chart-neg" : "chart-pos") + (index === monthIndex ? " selected" : ""),
        x: x(index) - barWidth / 2, y: Math.min(zero, y(value)), width: barWidth, height: Math.max(1, Math.abs(y(value) - zero))}));
    }
  } else {
    const points = [left + "," + y(opening), ...data.map((value, index) => x(index) + "," + y(value))].join(" ");
    svg.append(svgNode("polygon", {class: "area", points: left + "," + zero + " " + points + " " + x(rows.length - 1) + "," + zero}));
    svg.append(svgNode("polyline", {class: "line", points}));
    svg.append(svgNode("line", {class: "month-guide", x1: x(monthIndex), x2: x(monthIndex), y1: plotTop, y2: plotEnd}));
    svg.append(svgNode("circle", {class: "marker", cx: x(monthIndex), cy: y(data[monthIndex]), r: 4.5}));
  }
  const purchase = rows.findIndex(row => row.housing === "purchase");
  if (purchase >= 0) {
    svg.append(svgNode("line", {class: "purchase-guide", x1: x(purchase), x2: x(purchase), y1: plotTop, y2: plotEnd}));
  }
  const refixMonth = result.baseline_refix_month;
  const refix = rows.findIndex(row => row.month === refixMonth);
  if (refix >= 0) {
    svg.append(svgNode("line", {class: "refix-guide", x1: x(refix), x2: x(refix), y1: plotTop, y2: plotEnd}));
  }
  const refixNote = byId("refix-note");
  refixNote.hidden = !refixMonth;
  refixNote.classList.toggle("marked", refix >= 0);
  refixNote.textContent = refixMonth ? "Конец фиксации: " + monthLabel(refixMonth)
    + (refix < 0 ? " · за пределами графика" : "") : "";
  const birthMonth = result.forecast_maternity ? values.birth.slice(0, 7) : null;
  const birth = rows.findIndex(row => row.month === birthMonth);
  const lossMonth = result.forecast_loss_month;
  const loss = rows.findIndex(row => row.month === lossMonth);
  const names = [subtitle];
  for (const [index, month, marker, label, radius] of [
    [loss, lossMonth, "loss-marker", "Потеря работы", loss === birth ? 8.5 : 5.5],
    [birth, birthMonth, "birth-marker", "Рождение ребёнка", 5.5],
  ]) {
    if (index < 0) continue;
    names.push(label + ": " + monthLabel(month));
    svg.append(svgNode("circle", {class: marker, cx: x(index), cy: y(data[index]), r: radius}));
  }
  svg.setAttribute("aria-label", names.join(" · "));
  const ticks = new Set(Array.from({length: 5}, (_, i) => Math.round((rows.length - 1) * i / 4)));
  for (const index of ticks) {
    const label = rows[index].month.split("-").reverse().map((part, i) => i === 1 ? part.slice(2) : part).join(".");
    svg.append(svgNode("text", {x: x(index), y: 237, "text-anchor": "middle"}, label));
  }
  svg.addEventListener("click", event => {
    const box = svg.getBoundingClientRect();
    const index = Math.floor(((event.clientX - box.left) / box.width * width - left) / spacing);
    selectMonth(index);
  });
  byId("chart").replaceChildren(svg);
  byId("timeline-sub").textContent = subtitle + ", €";
  for (const item of document.querySelectorAll(".flow-legend")) item.hidden = !byMonth;
  byId("birth-legend").hidden = birth < 0;
  byId("loss-legend").hidden = loss < 0;
  byId("purchase-legend").hidden = purchase < 0;
  byId("jump-purchase").hidden = purchase < 0;
  const range = byId("month-range");
  range.value = monthIndex;
  range.setAttribute("aria-valuetext", monthLabel(rows[monthIndex].month) + ", " + signed(data[monthIndex]));
}

function selectMonth(index) {
  if (!result) return;
  const rows = budgetRows();
  if (!rows) return;
  monthIndex = Math.min(Math.max(index, 0), rows.length - 1);
  renderChart();
  renderMonth();
}

function formatDuration(totalMonths) {
  const years = Math.floor(totalMonths / 12);
  const months = totalMonths % 12;
  return [years && yearsLabel.format(years), months && monthsLabel.format(months)].filter(Boolean).join(" и ");
}

function renderSavings() {
  const savings = result.savings;
  const date = savings.purchase_month === null ? null : monthLabel(savings.purchase_month);
  const messages = {
    missing_inputs: "Укажите текущие накопления в параметрах. Если их нет, введите 0.",
    missing_rent: "Укажите текущую аренду со счетами. Если аренды нет, введите 0.",
    no_surplus: "На горизонте прогноза доходы ни в одном месяце не превышают расходы.",
    beyond_horizon: "Цель не достигнута за " + formatDuration(values.horizon) + " прогноза.",
  };
  const status = byId("savings-status");
  if (savings.status === "ready") {
    status.replaceChildren(
      element("strong", {class: "savings-duration"}, formatDuration(savings.months) || "Капитала уже достаточно"),
      "Первый платёж — " + date,
    );
  } else {
    status.textContent = messages[savings.status];
  }
  const line = (label, amount, components = []) => element("li", {},
    element("div", {class: "budget-row"}, element("span", {}, label), element("strong", {}, amount)),
    ...(components.length ? [element("ul", {class: "budget-list savings-components"}, ...components)] : []));
  const cost = (label, amount, components) => line(label, precise.format(amount), components);
  const reserveCosts = [
    cost("Стартовый платёж по ипотеке", result.payment),
    cost("Расходы собственника", values.owner_cost),
    cost("Быт", result.timeline[0].expenses.living),
  ];
  if (values.car && values.car_running) reserveCosts.push(cost("Текущие расходы на авто", values.car_running));
  reserveCosts.push(cost("Обязательные расходы в месяц без прочих долгов", savings.reserve_monthly));
  if (savings.reserve_debt) reserveCosts.push(cost("Платежи по долгам за период резерва", savings.reserve_debt));
  const purchaseCosts = [
    cost("Первоначальный взнос", values.price - result.principal),
    cost("Оформление сделки", values.closing),
    cost("Мебель и стартовый ремонт", values.furnishing),
  ];
  if (values.car && values.car_upfront) purchaseCosts.push(cost("Разовая покупка авто", values.car_upfront));
  purchaseCosts.push(cost("Аварийный резерв за " + values.emergency_months + " мес.", savings.reserve, reserveCosts));
  byId("savings-breakdown").replaceChildren(
    line("Начало прогноза", monthLabel(values.savings_start)),
    line("Аренда со счетами", values.rent === null ? "Не указана" : precise.format(values.rent)),
    line("Текущие накопления", values.capital === null ? "Не указаны" : precise.format(values.capital)),
    cost("Капитал к покупке без стресс-резерва", savings.target, purchaseCosts),
    line("Осталось накопить", savings.remaining === null ? "—" : precise.format(savings.remaining)),
  );
}

function bindSavingsDetails() {
  const details = byId("savings-details");
  const trigger = details.querySelector("summary");
  let preview = false;
  details.addEventListener("pointerenter", event => {
    if (event.pointerType === "mouse" && !details.open) {
      preview = true;
      details.open = true;
    }
  });
  details.addEventListener("pointerleave", () => {
    if (preview) details.open = false;
    preview = false;
  });
  trigger.addEventListener("click", event => {
    if (!preview) return;
    event.preventDefault();
    preview = false;
  });
  details.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !details.open) return;
    details.open = false;
    preview = false;
  });
}

function render() {
  const yearly = values.refix_stress && values.fixed_months === 0 ? values.refix_pct : values.rate_pct;
  byId("property").textContent = [money(values.price), number.format(values.down_pct) + "% взнос",
    number.format(yearly) + "% годовых на старте", values.term_years + " лет"].join(" · ");
  const maternity = result.forecast_maternity;
  const notes = [];
  for (const key of ["my_salary", "her_salary"]) {
    const input = byId("main-field-" + key);
    if (fields[key].optional) input.placeholder = result.net_salaries
      ? "Авто: " + precise.format(result.net_salaries[key]) : "Авто из брутто";
  }
  if (maternity) notes.push("Отпуск с " + dateLabel(maternity.leave_start) + " · возврат к работе " + dateLabel(maternity.return_day));
  if (result.forecast_loss_month) notes.push("Потеря работы: " + monthLabel(result.forecast_loss_month)
    + " · возврат зарплаты: " + monthLabel(monthFromNumber(monthNumber(result.forecast_loss_month) + values.my_loss_length)));
  if (values.refix_stress && (result.baseline_refix_month || values.fixed_months === 0)) {
    notes.push((values.fixed_months === 0 ? "Стресс-ставка с первого платежа: " : "Стресс-ставка после фиксации: ")
     + number.format(values.refix_pct) + "%");
  }
  byId("forecast-note").textContent = notes.join(" · ") || "План покупки и жизни с ипотекой · без стресс-событий";
  renderSavings();
  byId("assumptions").hidden = result.forecast_warnings.length === 0;
  byId("warnings").replaceChildren(...result.forecast_warnings.map(warning => element("li", {}, warning)));
  const unavailable = !budgetRows();
  byId("timeline-unavailable").hidden = !unavailable;
  byId("budget-workspace").hidden = unavailable;
  if (!unavailable) {
    syncMonthSliders(budgetRows().length - 1);
    selectMonth(monthIndex ?? 0);
  }
}

function showError(message) {
  byId("error").textContent = message || "";
  byId("error").hidden = !message;
}

function displayBudget(payload) {
  result = payload;
  render();
  byId("savings-panel").hidden = false;
  byId("results").classList.remove("recalculating");
  byId("results").hidden = false;
  showError(null);
}

async function recalculate(id) {
  try {
    const payload = await budgetBackend.calculate(values);
    if (id !== requestId) return;
    displayBudget(payload);
  } catch (error) {
    if (id !== requestId) return;
    result = null;
    byId("results").hidden = true;
    byId("results").classList.remove("recalculating");
    byId("property").textContent = "";
    showError("Не удалось пересчитать бюджет. " + (error.message || ""));
  }
}

function recalcSoon() {
  clearTimeout(timer);
  const id = ++requestId;
  result = null;
  byId("savings-panel").hidden = true;
  const results = byId("results");
  if (document.activeElement?.matches(".event-slider input") && !results.hidden) {
    results.classList.add("recalculating");
  } else {
    results.hidden = true;
  }
  byId("property").textContent = "Пересчёт бюджета…";
  showError(null);
  timer = setTimeout(() => recalculate(id), 130);
}

function syncField(key) {
  for (const [input, type] of inputs.get(key) || []) {
    if (type === "radio") input.checked = input.value === values[key];
    else if (type === "checkbox") input.checked = values[key];
    else input.value = key === "birth" ? values[key].slice(0, 7) : values[key] ?? "";
  }
  if (key === "child") byId("birth-control").hidden = !values.child;
  if (key === "my_loss") byId("loss-control").hidden = !values.my_loss;
  if (key === "refix_stress") byId("refix-control").hidden = !values.refix_stress;
}

function sliderMonth(offset) {
  return monthFromNumber(monthNumber(values.savings_start) + offset);
}

function showEventMonth(key, offset) {
  const slider = byId(key + "-range");
  const outside = offset < Number(slider.min) || offset > Number(slider.max);
  const label = monthLabel(sliderMonth(offset)) + (outside ? " · вне прогноза" : "");
  byId(key + "-month").value = label;
  slider.setAttribute("aria-valuetext", label);
}

function syncMonthSliders(last) {
  byId("month-range").max = last;
  for (const [key, offset] of [
    ["birth", monthNumber(values.birth) - monthNumber(values.savings_start)],
    ["loss", values.my_loss_start - 1],
  ]) {
    const slider = byId(key + "-range");
    slider.min = 0;
    slider.max = last;
    slider.value = Math.min(last, Math.max(0, offset));
    showEventMonth(key, offset);
  }
}

function setValue(key, value) {
  values[key] = value;
  syncField(key);
  recalcSoon();
}

function register(key, input, type) {
  if (!inputs.has(key)) inputs.set(key, []);
  inputs.get(key).push([input, type]);
  input.addEventListener("change", () => {
    if (type === "checkbox") setValue(key, input.checked);
    else if (type === "number" && input.value === "" && fields[key].optional && !input.validity.badInput) setValue(key, null);
    else if (!input.checkValidity()) {
      input.reportValidity();
      syncField(key);
    } else setValue(key, type === "number" ? input.valueAsNumber : key === "birth" ? input.value + "-01" : input.value);
  });
  syncField(key);
}

function renderControls() {
  for (const key of ["child", "my_loss", "car", "refix_stress"].filter(key => fields[key])) {
    const toggle = element("input", {type: "checkbox", role: "switch"});
    byId("switches").append(element("label", {class: "toggle"}, toggle, fields[key].label));
    register(key, toggle, "checkbox");
  }
  byId("reserve-control").append(parameterField("emergency_months", fields.emergency_months, "overview-field"));
  byId("refix-control").append(parameterField("refix_pct", fields.refix_pct, "overview-field"));
  const birthSlider = byId("birth-range");
  birthSlider.addEventListener("input", () => showEventMonth("birth", Number(birthSlider.value)));
  birthSlider.addEventListener("change", () => setValue("birth", sliderMonth(Number(birthSlider.value)) + "-01"));
  const lossSlider = byId("loss-range");
  lossSlider.addEventListener("input", () => showEventMonth("loss", Number(lossSlider.value)));
  lossSlider.addEventListener("change", () => setValue("my_loss_start", Number(lossSlider.value) + 1));
  const duration = byId("loss-duration");
  duration.min = fields.my_loss_length.min;
  duration.max = fields.my_loss_length.max;
  register("my_loss_length", duration, "number");
}

function parameterField(key, spec, prefix) {
  const id = prefix + "-" + key;
  let input;
  let type = key === "birth" ? "month" : spec.kind;
  if (type === "select") {
    input = element("select", {id}, ...Object.entries(spec.options).map(([value, label]) => element("option", {value}, label)));
  } else {
    if (type === "bool") type = "checkbox";
    if (type === "integer") type = "number";
    input = element("input", {id, type,
      min: type === "number" ? (spec.min ?? 0) : type === "date" ? "2020-01-01" : type === "month" ? "2020-01" : null,
      max: type === "number" ? (spec.max ?? 100000000) : type === "date" ? "2100-12-31" : type === "month" ? (key === "birth" ? "2120-12" : "2100-12") : null,
      step: type === "number" ? (spec.step ?? (spec.kind === "integer" ? 1 : "any")) : null,
      required: !spec.optional && type !== "checkbox" ? "" : null,
      placeholder: spec.optional ? (key === "my_loss_dvz" || key.endsWith("_salary") ? "Авто из брутто" : "Не указано") : null,
    });
  }
  const field = element("div", {class: "param-field"},
    element("label", {for: id}, spec.label),
    action("i", "info-mark", () => explainField(key), {"aria-label": "Пояснение к полю «" + spec.label + "»"}),
    input, element("span", {class: "unit"}, spec.unit),
  );
  if (key === "fixed_months") {
    field.append(element("div", {class: "presets fixed-presets", role: "group", "aria-label": "Варианты срока фиксации"},
      ...[1, 3, 5, 10].map(years => action(yearsLabel.format(years), "button", () => setValue(key, years * 12)))));
  }
  register(key, input, type);
  return field;
}

function renderHousingPresets() {
  const presets = byId("housing-presets");
  for (const [name, preset] of Object.entries(settings.apartments)) {
    const label = [name, money(preset.price)];
    if (typeof preset.car === "boolean") label.push(preset.car ? "с авто" : "без авто");
    presets.append(action(label.join(" · "), "button", () => {
      const overrides = {valuation: null, ...preset};
      Object.assign(values, overrides);
      for (const name of Object.keys(overrides)) syncField(name);
      recalcSoon();
    }));
  }
}

function renderSettings() {
  const groups = [
    ["housing", "Квартира и ипотека", [
      ["Объект", ["price", "owner_cost", "closing", "furnishing"]],
      ["Ипотека", ["down_pct", "term_years", "rate_pct", "fixed_months"]],
    ]],
    ["income", "Доходы", [
      ["Зарплаты", ["my_gross", "my_salary", "her_gross", "her_salary"]],
      ["Текущие накопления", ["capital"]],
    ]],
    ["expenses", "Расходы", [
      ["Быт и обязательства", [...livingKeys, "other_debt", "other_debt_months", "rent"]],
      ["Ежегодные расходы", ["annual_medical", "annual_vacation"],
        element("p", {}, "Медицина списывается в январе, отпуск — в августе, как на аренде, так и после покупки.")],
      ["Ребёнок", ["child_cost", "child_upfront"]],
      ["Автомобиль", ["car_running", "car_upfront"]],
      ["Добровольные инвестиции", ["pension", "etf", "investing"]],
    ]],
    ["advanced", "Расширенные настройки", [
      ["Горизонт и резерв", ["savings_start", "horizon", "emergency_months"]],
      ["Отпуск и пособия", ["return_months", "maternity_eligible", "parental_eligible", "maternity_manual", "birth_grant"],
        element("p", {}, "Сроки и формулы выплат — в разделе ", element("a", {href: "#sources"}, "«Источники»"), ".")],
      ["Налоговые корректировки", ["tax_bonus", "tax_recipient", "tax_refund", "refund_month"]],
    ]],
  ];
  const tabList = element("div", {class: "chart-modes settings-tabs", role: "tablist", "aria-label": "Разделы параметров"});
  const tabs = [], panels = [];
  function select(index, focus = false) {
    tabs.forEach((tab, i) => {
      tab.setAttribute("aria-selected", i === index);
      tab.tabIndex = i === index ? 0 : -1;
      panels[i].hidden = i !== index;
    });
    if (focus) tabs[index].focus();
  }
  for (const [key, title, sections] of groups) {
    const index = tabs.length;
    const tabId = "settings-tab-" + key, panelId = "settings-panel-" + key;
    tabs.push(action(title, "", () => select(index), {id: tabId, role: "tab", "aria-controls": panelId}));
    panels.push(element("div", {id: panelId, role: "tabpanel", "aria-labelledby": tabId},
      ...sections.map(([heading, keys, intro]) => element("section", {class: "panel source-panel"},
        element("h2", {}, heading), ...(intro ? [intro] : []),
        element("div", {class: "param-grid primary-grid"}, ...keys.filter(key => fields[key])
          .map(key => parameterField(key, fields[key], "main-field")))))));
  }
  tabList.append(...tabs);
  tabList.addEventListener("keydown", event => {
    const index = tabs.indexOf(event.target);
    if (index < 0) return;
    const last = tabs.length - 1;
    const next = {ArrowLeft: (index + last) % tabs.length, ArrowRight: (index + 1) % tabs.length, Home: 0, End: last}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    select(next, true);
  });
  byId("parameters-content").replaceChildren(tabList, ...panels);
  select(0);
}

function renderSources() {
  byId("checked-date").textContent = "Дата проверки правил " + dateLabel(settings.checked_on);
  const reference = element("ul", {}, ...Object.keys(settings.sources).map(key => element("li", {}, sourceNode(key))));
  byId("sources-content").replaceChildren(
    element("section", {class: "panel source-panel"}, element("h2", {}, "Исходные данные"),
      element("p", {}, "Сценарии жилья на обзоре используют заданные пользователем цены и оценки затрат, а не рыночные данные. Доходы, расходы, аренду и накопления можно изменить на вкладке «Параметры».")),
    element("section", {class: "panel source-panel"}, element("h2", {}, "Словацкие правила"),
      element("p", {}, "Выплаты моделируются в месяце права, по введённым суммам. Детский бонус и разовый возврат требуют подтверждения и по умолчанию равны нулю. Ставки rodičovský на 2027 взяты из проекта, дальше в расчёте они постоянны."),
      element("ul", {},
        element("li", {}, `Materské: в модели отпуск начинается за ${inputValue("lead_days")} до родов, выплаты — до ${inputValue("maternity_weeks")}. Сумма равна дневному DVZ с учётом лимита × ${inputValue("maternity_rate")} × дни права, с округлением вверх до €0,10. `, sourceNode("mat_rule")),
        element("li", {}, `Prídavok na dieťa: ${inputValue("child_allowance")} с месяца рождения. `, sourceNode("allowance")),
        element("li", {}, "Rodičovský: применяется базовая или повышенная ставка по году и статусу materské. ", sourceNode("parental"), " · ", sourceNode("parental27")),
        element("li", {}, "Пособие по безработице: дневной DVZ с учётом лимита × дни месяца × доля по месяцу безработицы ("
          + Array.from({length: 6}, (_, i) => inputValue("unemployment_rate_" + (i + 1))).join(" / ")
          + "). Если нет подтверждённого DVZ, оценка использует стабильное брутто за два года. ", sourceNode("unemployment"))),
      element("p", {}, "§ 13 закона 90/2016 предусматривает для заявителей от 18 до 35 лет включительно отсрочку тела кредита или снижение платежа до половины на 36 месяцев при рождении или усыновлении. Нужны письменная заявка в течение шести месяцев, свидетельство о рождении и изменение договора. Модель использует выбранную вами дату старта и исходный срок кредита."),
      reference),
  );
}

function navigate() {
  const requested = location.hash.slice(1);
  const page = ["overview", "parameters", "sources"].includes(requested) ? requested : "overview";
  for (const tab of document.querySelectorAll("nav a[data-page]")) {
    if (tab.dataset.page === page) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
    byId(tab.dataset.page).hidden = tab.dataset.page !== page;
  }
  window.scrollTo(0, 0);
}

function downloadSettings() {
  const output = structuredClone(settings);
  for (const group of Object.values(output.groups)) {
    for (const [key, field] of Object.entries(group.fields)) field.value = values[key];
  }
  const url = URL.createObjectURL(new Blob([JSON.stringify(output, null, 2) + "\n"], {type: "application/json"}));
  const link = element("a", {href: url, download: "settings.personal.json"});
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function importedValues(data) {
  const isRecord = value => value !== null && typeof value === "object" && !Array.isArray(value);
  if (!isRecord(data?.groups)) throw new Error("Выберите JSON-файл, экспортированный из дашборда.");
  const overrides = {};
  for (const group of Object.values(data.groups)) {
    if (!isRecord(group?.fields)) throw new Error("Некорректная структура настроек.");
    for (const [key, field] of Object.entries(group.fields)) {
      if (!Object.hasOwn(fields, key)) continue;
      if (!isRecord(field) || !Object.hasOwn(field, "value") || Object.hasOwn(overrides, key)) {
        throw new Error("Некорректное поле настроек: " + fields[key].label + ".");
      }
      overrides[key] = field.value;
    }
  }
  if (!Object.keys(overrides).length) throw new Error("В файле нет совместимых настроек.");
  return {...values, ...overrides};
}

async function importSettings(file) {
  const button = byId("import-settings");
  const status = byId("import-status");
  const id = requestId;
  button.disabled = true;
  status.hidden = false;
  status.textContent = "Проверка настроек…";
  try {
    let data;
    try {
      data = JSON.parse(await file.text());
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
      throw new Error("Файл не содержит корректный JSON.");
    }
    const candidate = importedValues(data);
    const payload = await budgetBackend.calculate(candidate);
    if (id !== requestId) throw new Error("Параметры изменились во время проверки. Повторите импорт.");
    clearTimeout(timer);
    ++requestId;
    values = candidate;
    for (const key of Object.keys(fields)) syncField(key);
    renderSources();
    displayBudget(payload);
    status.textContent = "Настройки импортированы. Файл на диске не изменён.";
  } catch (error) {
    status.textContent = "Не удалось импортировать настройки. " + error.message;
  } finally {
    button.disabled = false;
  }
}

async function init() {
  try {
    settings = await budgetBackend.loadSettings();
    fields = Object.assign({}, ...Object.values(settings.groups).map(group => group.fields));
    values = Object.fromEntries(Object.entries(fields).map(([key, spec]) => [key, spec.value]));
    renderControls();
    renderSettings();
    renderHousingPresets();
    renderSources();
    bindSavingsDetails();
    byId("download").addEventListener("click", downloadSettings);
    const settingsFile = byId("settings-file");
    byId("import-settings").addEventListener("click", () => settingsFile.click());
    settingsFile.addEventListener("change", () => {
      const file = settingsFile.files[0];
      settingsFile.value = "";
      if (file) void importSettings(file);
    });
    byId("reset").addEventListener("click", () => {
      byId("import-status").hidden = true;
      for (const [key, spec] of Object.entries(fields)) {
        values[key] = spec.value;
        syncField(key);
      }
      recalcSoon();
    });
    byId("month-range").addEventListener("input", event => selectMonth(Number(event.target.value)));
    byId("jump-purchase").addEventListener("click", () => selectMonth(budgetRows().findIndex(row => row.housing === "purchase")));
    byId("prev-month").addEventListener("click", () => selectMonth(monthIndex - 1));
    byId("next-month").addEventListener("click", () => selectMonth(monthIndex + 1));
    for (const button of document.querySelectorAll("[data-chart]")) {
      button.addEventListener("click", () => {
        mode = button.dataset.chart;
        for (const item of document.querySelectorAll("[data-chart]")) item.setAttribute("aria-pressed", String(item === button));
        if (result) renderChart();
      });
    }
    navigate();
    window.addEventListener("hashchange", navigate);
    await recalculate(++requestId);
  } catch (error) {
    showError(error.message || "Не удалось открыть дашборд.");
  }
}
init();

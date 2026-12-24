// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.pages["fbr-dashboard"].on_page_load = (wrapper) => {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("FBR Dashboard"),
		single_column: true,
	});
	wrapper.dashboard = new fbr_e_invoicing.Dashboard(page);
	$(wrapper).on("hide", () => wrapper.dashboard.hide());
};

frappe.pages["fbr-dashboard"].on_page_show = (wrapper) => wrapper.dashboard.show();

fbr_e_invoicing.Dashboard = class {
	// Why FBR does not have an invoice, the most urgent first: label and color.
	static STATES = {
		unconfirmed: [__("Look Up in IRIS"), "red"],
		rejected: [__("Rejected"), "red"],
		failed: [__("Could Not Be Sent"), "orange"],
		not_reported: [__("Not Sent"), "orange"],
		waiting: [__("Waiting"), "blue"],
	};
	// What the report FBR Invoice Status calls them. The others have no name of their own there.
	static STATUSES = { rejected: "Invalid", failed: "Error" };
	static DOCTYPES = ["Sales Invoice", "POS Invoice"];
	static MAX_SHOWN = 100;
	// While many invoices are being sent, one refresh is enough for all of them.
	static REFRESH_AFTER = 5000;

	constructor(page) {
		this.page = page;
		this.state = "";
		this.selected = new Set();
		this.on_list_update = (data) => this.refresh_later(data);

		this.$body = $(`<div class="fbr-dashboard"><p class="text-muted">${__("Loading...")}</p></div>`);
		this.$body.appendTo(page.main);
		this.company_field = page.add_field({
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Select",
			change: () => {
				const company = this.company_field.get_value();
				if (!company || company === this.company) return;
				this.company = company;
				this.state = "";
				this.selected.clear();
				this.refresh();
			},
		});
		page.set_secondary_action(__("Refresh"), () => this.refresh());
		for (const doctype of ["FBR Queue", "FBR Logs", "FBR Incident", "FBR Closing", "FBR Comparison"]) {
			if (frappe.model.can_read(doctype)) {
				page.add_menu_item(__(doctype), () => frappe.set_route("List", doctype));
			}
		}
		this.bind_events();
	}

	// ------------------------------------------------------------ data

	show() {
		const { company } = frappe.route_options || {};
		if (company) this.company = company;
		frappe.route_options = null;
		this.is_visible = true;
		frappe.realtime.off("list_update", this.on_list_update);
		frappe.realtime.on("list_update", this.on_list_update);
		this.refresh();
	}

	hide() {
		this.is_visible = false;
		frappe.realtime.off("list_update", this.on_list_update);
	}

	refresh_later(data) {
		if (this.timer || !fbr_e_invoicing.Dashboard.DOCTYPES.includes(data?.doctype)) return;
		this.timer = setTimeout(() => {
			this.timer = null;
			if (this.is_visible) this.refresh();
		}, fbr_e_invoicing.Dashboard.REFRESH_AFTER);
	}

	async refresh() {
		const request = (this.request = (this.request || 0) + 1);
		this.$body.css("opacity", this.data ? 0.6 : 1);
		try {
			const data = await fbr_e_invoicing.call("fbr_dashboard.get_dashboard", { company: this.company });
			if (request !== this.request) return;
			this.data = data;
			this.keep_place(() => this.render());
			// The lists give up their subscription when an update arrives while they are hidden.
			for (const doctype of fbr_e_invoicing.Dashboard.DOCTYPES) {
				frappe.realtime.emit("doctype_subscribe", doctype);
			}
		} catch {
			if (!this.data) this.$body.html(`<p class="text-muted">${__("Could not be loaded.")}</p>`);
		} finally {
			if (request === this.request) this.$body.css("opacity", 1);
		}
	}

	// ------------------------------------------------------------ events

	bind_events() {
		this.$body.on("click", "[data-route]", (event) => {
			event.preventDefault();
			frappe.set_route(...$(event.currentTarget).data("route"));
		});
		this.$body.on("click", "[data-state]", (event) => {
			this.state = event.currentTarget.dataset.state;
			this.keep_place(() => this.render_invoices());
		});
		this.$body.on("change", "[data-invoice]", (event) => {
			const { dataset, checked } = event.currentTarget;
			this.selected[checked ? "add" : "delete"](dataset.invoice);
			this.render_selection();
		});
		this.$body.on("change", ".fbr-select-all", (event) => {
			for (const row of this.get_shown_invoices().filter((row) => this.may_post(row))) {
				this.selected[event.currentTarget.checked ? "add" : "delete"](this.get_key(row));
			}
			this.keep_place(() => this.render_invoices());
		});
		this.$body.on("click", ".fbr-post", () => this.post_selected());
		this.$body.on("mouseenter", ".fbr-day", (event) => this.show_tooltip(event.currentTarget));
		this.$body.on("mouseleave", ".fbr-plot", () => this.$body.find(".fbr-tooltip").prop("hidden", true));
	}

	async post_selected() {
		await fbr_e_invoicing.post_many(this.get_selected_invoices());
		this.selected.clear();
		this.refresh();
	}

	// ------------------------------------------------------------ page

	// Drawing again would take the focus away from somebody who works with the keyboard, and
	// close what is open.
	keep_place(draw) {
		const $focus = $(document.activeElement).filter((_, element) => $.contains(this.$body[0], element));
		const { state, invoice } = $focus.get(0)?.dataset || {};
		const is_open = this.$body.find("details").prop("open");
		draw();
		this.$body.find("details").prop("open", Boolean(is_open));
		if (!$focus.length) return;
		const $same = this.$body
			.find("[data-state], [data-invoice], .fbr-select-all, .fbr-post")
			.filter((_, element) => {
				if (state !== undefined) return element.dataset.state === state;
				if (invoice !== undefined) return element.dataset.invoice === invoice;
				return [".fbr-select-all", ".fbr-post"].some(
					(name) => $focus.is(name) && $(element).is(name)
				);
			});
		$same.first().trigger("focus");
	}

	render() {
		const data = this.data;
		this.company = data.company;
		this.show_companies();
		this.show_mode();
		if (!data.company) {
			this.$body.html(this.get_empty(__("There is no Company yet.")));
			return;
		}
		const main = data.may_read_invoices
			? `<section class="fbr-card fbr-invoices"></section>${this.get_trend()}`
			: this.get_empty(__("Your roles do not let you read invoices."));
		const side = [this.get_steps(), this.get_scenarios(), this.get_return(), this.get_closing()].join("");
		this.$body.html(`
			${this.get_notices()}
			${data.may_read_invoices ? this.get_tiles() : ""}
			<div class="fbr-columns">
				<div class="fbr-main">${main}</div>
				${side ? `<div class="fbr-side">${side}</div>` : ""}
			</div>
		`);
		fbr_e_invoicing.show_steps(this.$body.find(".fbr-steps"), data.steps, data.production);
		if (data.may_read_invoices) this.render_invoices();
	}

	show_companies() {
		const { companies, company } = this.data;
		const df = this.company_field.df;
		df.options = companies;
		df.hidden = companies.length < 2 && companies[0] === company;
		this.company_field.refresh();
		this.company_field.set_input(company);
		this.page.page_form.toggleClass("hide", Boolean(df.hidden || !companies.length));
	}

	show_mode() {
		const { company, enabled, production, mode } = this.data;
		if (!company) return this.page.clear_indicator();
		if (!enabled) return this.page.set_indicator(__("Off"), "gray");
		if (!mode) return this.page.set_indicator(__("Mode Missing"), "red");
		return production
			? this.page.set_indicator(__("Reporting to FBR"), "green")
			: this.page.set_indicator(__("Testing"), "orange");
	}

	get_empty(text) {
		return `<section class="fbr-card fbr-empty">${fbr_e_invoicing.escape(text)}</section>`;
	}

	get_route(...route) {
		return `href="#" data-route="${fbr_e_invoicing.escape(JSON.stringify(route))}"`;
	}

	money(value) {
		return fbr_e_invoicing.escape(format_currency(value, this.data.currency, 0));
	}

	date(value) {
		return fbr_e_invoicing.escape(frappe.datetime.str_to_user(value));
	}

	get_notices() {
		const { enabled, production, company } = this.data;
		const notices = [...this.data.notices];
		if (!enabled) {
			const text = __("FBR Digital Invoicing is off for {0}. No invoice is sent to FBR.", [company]);
			notices.unshift({ color: "gray", text, route: ["Form", "Company", company] });
		} else if (!production) {
			const text = __("These are tests. What FBR's test system accepts is not a tax invoice.");
			notices.unshift({ color: "orange", text, route: ["Form", "Company", company] });
		}
		return notices
			.map(
				({ color, text, route }) => `<div class="fbr-notice" role="status">
					<i class="fbr-dot" style="background: var(--${color}-500)"></i>
					<span>${fbr_e_invoicing.escape(strip_html(text))}</span>
					${route.length ? `<a ${this.get_route(...route)}>${__("Open")}</a>` : ""}
				</div>`
			)
			.join("");
	}

	// ------------------------------------------------------------ tiles

	get_tiles() {
		const { company, counts, month, allowance, since, sees_all_invoices } = this.data;
		const urgent = Object.entries(counts).reduce(
			(total, [state, count]) => (state === "waiting" ? total : total + count),
			0
		);
		const period = { company, from_date: month.from_date, to_date: frappe.datetime.get_today() };
		const tiles = [
			{
				label: __("Need Attention"),
				value: urgent,
				note:
					urgent || !sees_all_invoices
						? __("Since {0}", [this.date(since)])
						: __("Nothing to do since {0}", [this.date(since)]),
				urgent: urgent > 0,
			},
			{
				label: __("Waiting to Be Sent"),
				value: counts.waiting,
				note: __("Sent automatically"),
				route: ["List", "FBR Queue"],
			},
			{
				label: __("Accepted This Month"),
				value: month.invoices,
				note: __("Sales of {0}", [this.money(month.value)]),
				route: ["query-report", "FBR Invoice Status", { ...period, fbr_status: "Valid" }],
			},
			{
				label: __("Taxes This Month"),
				value: this.money(month.tax),
				note: __("On accepted invoices"),
				route: ["query-report", "FBR Sales Tax Report", { ...period, fbr_status: "Valid" }],
			},
		];
		if (allowance) {
			tiles.push({
				label: __("Left to Correct This Month"),
				value: this.money(allowance.left),
				note: __("Of {0}, 10% of last month's sales", [this.money(allowance.limit)]),
			});
		}
		return `<div class="fbr-tiles">${tiles.map((tile) => this.get_tile(tile)).join("")}</div>`;
	}

	get_tile({ label, value, note, route, urgent }) {
		const content = `
			<div class="fbr-tile-label">${
				urgent ? `<i class="fbr-dot" style="background: var(--red-500)"></i> ` : ""
			}${label}</div>
			<div class="fbr-tile-value">${value}</div>
			<div class="fbr-tile-note">${note}</div>`;
		return route
			? `<a class="fbr-card fbr-tile" ${this.get_route(...route)}>${content}</a>`
			: `<div class="fbr-card fbr-tile">${content}</div>`;
	}

	// ------------------------------------------------------------ invoices

	get_key(row) {
		return `${row.doctype}/${row.name}`;
	}

	// One that FBR may have already is only sent again from the invoice, after a warning.
	may_post(row) {
		return row.state !== "unconfirmed" && frappe.model.can_submit(row.doctype);
	}

	get_shown_invoices() {
		return this.data.invoices
			.filter((row) => !this.state || row.state === this.state)
			.slice(0, fbr_e_invoicing.Dashboard.MAX_SHOWN);
	}

	// Only what is on the screen: what FBR accepts cannot be taken back.
	get_selected_invoices() {
		return this.get_shown_invoices().filter(
			(row) => this.may_post(row) && this.selected.has(this.get_key(row))
		);
	}

	render_invoices() {
		const { counts } = this.data;
		const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
		if (this.state && !counts[this.state]) this.state = "";
		const $card = this.$body.find(".fbr-invoices");
		if (!total) {
			$card.html(`<h2>${__("Invoices FBR Does Not Have")}</h2>
				<p class="fbr-empty">${
					this.data.sees_all_invoices
						? __("None. FBR has every invoice it should have.")
						: __("None that you may read.")
				}</p>`);
			return;
		}
		const rows = this.get_shown_invoices();
		const chip = (state, label, count) =>
			`<button type="button" class="btn btn-xs ${
				state === this.state ? "btn-primary" : "btn-default"
			}" data-state="${state}" aria-pressed="${state === this.state}">${label} ${count}</button>`;
		const chips = Object.entries(fbr_e_invoicing.Dashboard.STATES)
			.filter(([state]) => counts[state])
			.map(([state, [label]]) => chip(state, label, counts[state]));
		const shown = this.state ? counts[this.state] : total;
		const may_post = rows.some((row) => this.may_post(row));
		$card.html(`
			<div class="fbr-card-head">
				<h2>${__("Invoices FBR Does Not Have")}</h2>
				<button type="button" class="btn btn-primary btn-sm fbr-post" ${may_post ? "" : "hidden"}></button>
			</div>
			<div class="fbr-chips">${chip("", __("All"), total)}${chips.join("")}</div>
			<div class="fbr-table">
				<table class="table">
					<thead><tr>
						<th>${may_post ? `<input type="checkbox" class="fbr-select-all" aria-label="${__("Select All")}">` : ""}</th>
						<th>${__("Invoice")}</th>
						<th>${__("Customer")}</th>
						<th class="text-right">${__("Amount")}</th>
						<th>${__("FBR")}</th>
					</tr></thead>
					<tbody>${rows.map((row) => this.get_row(row)).join("")}</tbody>
				</table>
			</div>
			${
				rows.length < shown
					? `<p class="text-muted small mt-2">${__("The {0} most urgent of {1}.", [
							rows.length,
							shown,
					  ])}
						<a ${this.get_route("query-report", "FBR Invoice Status", {
							company: this.data.company,
							from_date: this.data.since,
							fbr_status: fbr_e_invoicing.Dashboard.STATUSES[this.state] || "",
						})}>${__("Show All")}</a></p>`
					: ""
			}`);
		this.render_selection();
	}

	get_row(row) {
		const [label, color] = fbr_e_invoicing.Dashboard.STATES[row.state];
		const key = this.get_key(row);
		const checkbox = this.may_post(row)
			? `<input type="checkbox" data-invoice="${fbr_e_invoicing.escape(key)}"
				${this.selected.has(key) ? "checked" : ""}
				aria-label="${fbr_e_invoicing.escape(__("Select {0}", [row.name]))}">`
			: "";
		const amount = format_currency(row.base_grand_total, this.data.currency);
		return `<tr>
			<td>${checkbox}</td>
			<td>${fbr_e_invoicing.link(row.doctype, row.name)}
				<div class="text-muted small">${this.date(row.posting_date)}</div></td>
			<td>${fbr_e_invoicing.escape(row.customer_name)}</td>
			<td class="text-right fbr-number">${fbr_e_invoicing.escape(amount)}</td>
			<td>${fbr_e_invoicing.pill(label, color)}
				<div class="small mt-1">${fbr_e_invoicing.as_html(strip_html(cstr(row.message)))}</div></td>
		</tr>`;
	}

	render_selection() {
		const rows = this.get_shown_invoices().filter((row) => this.may_post(row));
		const count = this.get_selected_invoices().length;
		this.$body
			.find(".fbr-post")
			.prop("disabled", !count)
			.text(count ? __("Post {0} to FBR", [count]) : __("Post to FBR"));
		this.$body
			.find(".fbr-select-all")
			.prop({ checked: count && count === rows.length, indeterminate: count && count < rows.length });
	}

	// ------------------------------------------------------------ chart

	get_trend() {
		const { dates, accepted, missing } = this.data.trend;
		const totals = dates.map((date, day) => accepted[day] + missing[day]);
		const highest = Math.max(...totals);
		const title = `<h2>${__("The Last {0} Days", [dates.length])}</h2>`;
		if (!highest) {
			return `<section class="fbr-card">${title}<p class="fbr-empty">${__(
				"No invoices."
			)}</p></section>`;
		}
		const ticks = this.get_ticks(highest);
		const top = ticks[ticks.length - 1];
		const height = (count) => `style="height: ${(100 * count) / top}%"`;
		const columns = dates.map(
			(date, day) => `<div class="fbr-day" data-day="${day}">
				${missing[day] ? `<i class="fbr-missing" ${height(missing[day])}></i>` : ""}
				${accepted[day] ? `<i class="fbr-accepted" ${height(accepted[day])}></i>` : ""}
			</div>`
		);
		// Every fifth day, counted back from today.
		const labels = dates.map((date, day) =>
			(dates.length - 1 - day) % 5 ? "" : `<span>${moment(date).format("D MMM")}</span>`
		);
		const sum = (counts) => counts.reduce((total, count) => total + count, 0);
		const summary = __("{0} invoices accepted by FBR, {1} not at FBR", [sum(accepted), sum(missing)]);
		const period = { company: this.data.company, from_date: dates[0], to_date: dates[dates.length - 1] };
		return `<section class="fbr-card">
			<div class="fbr-card-head">
				${title}
				<a class="small" ${this.get_route("query-report", "FBR Invoice Status", period)}>${__("Open Report")}</a>
			</div>
			<div class="fbr-legend small">
				<span><i class="fbr-accepted"></i>${__("Accepted")}</span>
				<span><i class="fbr-missing"></i>${__("Not at FBR")}</span>
			</div>
			<div class="fbr-chart" role="img" aria-label="${fbr_e_invoicing.escape(summary)}">
				<div class="fbr-axis">
					${ticks.map((tick) => `<span style="bottom: ${(100 * tick) / top}%">${tick}</span>`).join("")}
				</div>
				<div class="fbr-plot">
					${ticks.map((tick) => `<b style="bottom: ${(100 * tick) / top}%"></b>`).join("")}
					${columns.join("")}
					<div class="fbr-tooltip" hidden></div>
				</div>
				<div class="fbr-days">${labels.map((label) => `<div>${label}</div>`).join("")}</div>
			</div>
		</section>`;
	}

	// 0 and up to four round numbers, the last one above the highest column.
	get_ticks(highest) {
		const power = 10 ** Math.floor(Math.log10(highest / 4 || 1));
		const step = Math.max(
			1,
			[1, 2, 5, 10].map((n) => n * power).find((n) => n * 4 >= highest)
		);
		const count = Math.ceil(highest / step);
		return Array.from({ length: count + 1 }, (_, index) => index * step);
	}

	show_tooltip(column) {
		const day = cint(column.dataset.day);
		const { dates, accepted, missing } = this.data.trend;
		const row = (name, count, label) =>
			`<div><i class="${name}"></i><strong>${count}</strong> ${label}</div>`;
		const $tooltip = this.$body.find(".fbr-tooltip").html(`
			<div class="text-muted">${this.date(dates[day])}</div>
			${row("fbr-missing", missing[day], __("Not at FBR"))}
			${row("fbr-accepted", accepted[day], __("Accepted"))}`);
		$tooltip.prop("hidden", false);
		const middle = column.offsetLeft + column.offsetWidth / 2;
		const half = $tooltip.outerWidth() / 2;
		const width = column.parentElement.offsetWidth;
		$tooltip.css("left", Math.min(Math.max(middle, half), width - half));
	}

	// ------------------------------------------------------------ side

	get_steps() {
		if (this.data.steps.every((step) => step.done)) return "";
		return `<section class="fbr-card">
			<h2>${this.data.production ? __("Still to Do") : __("Set Up FBR Digital Invoicing")}</h2>
			<div class="fbr-steps"></div>
		</section>`;
	}

	get_scenarios() {
		const { scenarios, enabled } = this.data;
		if (!enabled || !scenarios.length) return "";
		const accepted = scenarios.filter((row) => row.accepted).length;
		const rows = scenarios.map(
			(row) => `<tr>
				<td>${fbr_e_invoicing.escape(row.scenario)}</td>
				<td>${fbr_e_invoicing.escape(row.sale_type)}</td>
				<td>${row.accepted ? fbr_e_invoicing.pill(__("Accepted"), "green") : ""}</td>
			</tr>`
		);
		return `<section class="fbr-card">
			<h2>${__("FBR's Test Cases")}</h2>
			<p class="text-muted small">${__(
				"PRAL asks for some of them before it hands out the Production Token. IRIS shows which ones."
			)}</p>
			<details>
				<summary>${__("{0} of {1} accepted", [accepted, scenarios.length])}</summary>
				<div class="fbr-table"><table class="table small"><tbody>${rows.join("")}</tbody></table></div>
			</details>
		</section>`;
	}

	// What to look at before the sales tax return of last month is filed.
	get_return() {
		const { tax_return } = this.data;
		if (!tax_return?.checks.length) return "";
		const states = {
			done: [__("Done"), "green"],
			open: [__("Check"), "orange"],
			missing: [__("To Do"), "gray"],
		};
		const rows = tax_return.checks.map(({ text, state, route }) => {
			const [label, color] = states[state];
			return `<li>${fbr_e_invoicing.pill(label, color)}
				<a ${this.get_route(...route)}>${fbr_e_invoicing.escape(text)}</a></li>`;
		});
		const month = moment(tax_return.from_date).format("MMMM YYYY");
		return `<section class="fbr-card">
			<h2>${__("Sales Tax Return for {0}", [fbr_e_invoicing.escape(month)])}</h2>
			<ul class="fbr-checks">${rows.join("")}</ul>
		</section>`;
	}

	get_closing() {
		const { closing } = this.data;
		if (!closing) return "";
		return `<section class="fbr-card">
			<h2>${__("Last Daily Closing")}</h2>
			<a ${this.get_route("Form", "FBR Closing", closing.name)}>${this.date(closing.from_date)}</a>
			${fbr_e_invoicing.pill(__(closing.result), closing.result === "Balanced" ? "green" : "orange")}
		</section>`;
	}
};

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
	static DOCTYPES = ["Sales Invoice", "POS Invoice", "FBR Scenario Test"];
	// The color of a test case that FBR's test system has not accepted.
	static TEST_COLORS = { Rejected: "red", "Could Not Be Sent": "orange" };
	static MAX_SHOWN = 100;
	// While many invoices are being sent, one refresh is enough for all of them.
	static REFRESH_AFTER = 5000;

	constructor(page) {
		this.page = page;
		this.state = "";
		this.selected = new Set();
		this.on_list_update = (data) => this.refresh_later(data);

		this.$body = $(`<div class="fbr-dashboard">
			<section class="fbr-message hide"></section>
			<div class="fbr-stack" data-part="notices"></div>
			<div data-part="cards"></div>
			<div class="fbr-columns">
				<div>
					<section data-part="invoices"></section>
					<section data-part="trend"></section>
				</div>
				<div class="fbr-side">
					<section data-part="steps"></section>
					<section data-part="deadlines"></section>
					<section data-part="scenarios"></section>
					<section data-part="tax_return"></section>
					<section data-part="closing"></section>
				</div>
			</div>
		</div>`).appendTo(page.main);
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
		page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh-cw");
		for (const doctype of [
			"FBR Queue",
			"FBR Logs",
			"FBR Incident",
			"FBR Closing",
			"FBR Comparison",
			"Tax Deadline",
		]) {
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
		if (!this.data) this.show_loading();
		this.$body.attr("aria-busy", true);
		let data;
		try {
			data = await fbr_e_invoicing.call("fbr_dashboard.get_dashboard", { company: this.company });
		} catch {
			// The message is on the screen already. What was loaded before stays.
		}
		if (request !== this.request) return;
		this.$body.attr("aria-busy", false);
		if (!data) {
			if (!this.data) return this.show_error();
			// What is on the screen belongs to the Company from before.
			this.company = this.data.company;
			this.company_field.set_input(this.company);
			return;
		}
		// The lists give up their subscription when an update arrives while they are hidden.
		for (const doctype of fbr_e_invoicing.Dashboard.DOCTYPES) {
			frappe.realtime.emit("doctype_subscribe", doctype);
		}
		// The last test case may be done before the job that sends them has ended.
		if (data.scenarios?.is_sending) this.refresh_later({ doctype: "FBR Scenario Test" });
		if (JSON.stringify(data) === JSON.stringify(this.data)) return;
		this.data = data;
		this.keep_place(() => this.render());
	}

	show_error() {
		this.show_message({
			icon: "triangle-alert",
			title: __("Could not be loaded."),
			action: { label: __("Try Again"), onclick: () => this.refresh() },
		});
	}

	// ------------------------------------------------------------ events

	bind_events() {
		this.$body.on("change", "[data-invoice]", (event) => {
			const { dataset, checked } = event.currentTarget;
			this.selected[checked ? "add" : "delete"](dataset.invoice);
			this.show_selection();
		});
		this.$body.on("change", ".fbr-select-all", (event) => {
			for (const row of this.get_shown_invoices().filter((row) => this.may_post(row))) {
				this.selected[event.currentTarget.checked ? "add" : "delete"](this.get_key(row));
			}
			this.keep_place(() => this.show_rows());
		});
	}

	async post_selected() {
		const rows = this.get_selected_invoices();
		const names = rows.filter((row) => row.state === "unconfirmed").map((row) => row.name);
		if (names.length && !(await fbr_e_invoicing.confirm_second_post(...names))) return;
		await fbr_e_invoicing.post_many(rows, names.length > 0);
		this.selected.clear();
		this.show_rows();
		this.refresh();
	}

	// ------------------------------------------------------------ page

	// Drawing again would take the focus away from somebody who works with the keyboard, and
	// close what is open.
	keep_place(draw) {
		// Not ":focus", which finds nothing while another window is in front.
		const $focus = this.$body.find(document.activeElement);
		const place = $focus.attr("data-place");
		const in_filter = Boolean($focus.closest(".fbr-filter").length);
		const is_open = this.$body.find("details").prop("open");
		draw();
		this.$body.find("details").prop("open", Boolean(is_open));
		if (place) this.$body.find(`[data-place="${CSS.escape(place)}"]`).trigger("focus");
		if (in_filter) {
			this.$body.find(".fbr-filter").find("[aria-checked=true], [aria-pressed=true]").trigger("focus");
		}
	}

	// One block of the page. Without content it is not there.
	show_part(name, { title, action, content } = {}) {
		const $part = this.$body.find(`[data-part="${name}"]`);
		$part.children(".fbr-chart").detach();
		$part.empty().toggleClass("hide", !content);
		if (!content) return;
		if (title) {
			const $head = $(`<div class="fbr-part-head"><h2></h2></div>`).appendTo($part);
			$head.children().text(title);
			if (action) $head.append(action);
		}
		$part.append(content);
	}

	// Instead of everything else.
	show_message(message) {
		const $message = this.$body.children(".fbr-message").empty();
		this.$body.children().toggleClass("hide", Boolean(message));
		$message.toggleClass("hide", !message);
		if (message) $message.append(fbr_e_invoicing.empty_state(message));
	}

	async show_loading() {
		this.show_message(null);
		const labels = [
			__("Need Attention"),
			__("Waiting to Be Sent"),
			__("Accepted This Month"),
			__("Taxes This Month"),
		];
		this.show_part("invoices", {
			content: frappe.ui.skeleton
				? frappe.ui.skeleton({ width: "100%", height: "240px" })
				: `<div class="fbr-note">${__("Loading...")}</div>`,
		});
		for (const name of ["trend", "steps", "deadlines", "scenarios", "tax_return", "closing"]) {
			this.show_part(name);
		}
		await this.show_cards(labels.map((label) => ({ label, loading: true })));
	}

	render() {
		const data = this.data;
		this.company = data.company;
		this.show_companies();
		this.show_mode();
		if (!data.company) {
			this.show_message({ icon: "building-2", title: __("There is no Company yet.") });
			return;
		}
		this.show_message(null);
		this.show_notices();
		this.show_cards(data.may_read_invoices ? this.get_cards() : []);
		this.show_invoices();
		this.show_trend();
		this.show_steps();
		this.show_deadlines();
		this.show_scenarios();
		this.show_return();
		this.show_closing();
		const $side = this.$body.find(".fbr-side");
		$side.toggleClass("hide", !$side.children(":not(.hide)").length);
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

	show_notices() {
		const { enabled, production, company } = this.data;
		const notices = [...this.data.notices];
		if (!enabled) {
			const text = __("FBR Digital Invoicing is off for {0}. No invoice is sent to FBR.", [company]);
			notices.unshift({ color: "gray", text, route: ["Form", "Company", company] });
		} else if (!production) {
			const text = __("These are tests. What FBR's test system accepts is not a tax invoice.");
			notices.unshift({ color: "orange", text, route: ["Form", "Company", company] });
		}
		// Screen readers read them out each time they are drawn.
		const shown = JSON.stringify(notices);
		if (shown === this.shown_notices) return;
		this.shown_notices = shown;
		this.show_part("notices", {
			content:
				notices.length &&
				notices.map(({ color, text, route }) =>
					fbr_e_invoicing.alert({ color, text: strip_html(text), route: route.length && route })
				),
		});
	}

	money(value) {
		return format_currency(value, this.data.currency, 0);
	}

	date(value) {
		return frappe.datetime.str_to_user(value);
	}

	// ------------------------------------------------------------ cards

	async show_cards(cards) {
		const drawing = (this.drawing = {});
		const $cards = cards.length && (await fbr_e_invoicing.stat_cards(cards));
		if (drawing === this.drawing) this.show_part("cards", { content: $cards });
	}

	get_cards() {
		const { company, counts, month, allowance, since, sees_all_invoices } = this.data;
		const { waiting, ...open } = counts;
		const urgent = Object.values(open).reduce((total, count) => total + count, 0);
		const period = { company, from_date: month.from_date, to_date: frappe.datetime.get_today() };
		const cards = [
			{
				label: __("Need Attention"),
				value: urgent,
				icon: urgent ? "triangle-alert" : "circle-check",
				caption:
					urgent || !sees_all_invoices
						? __("Since {0}", [this.date(since)])
						: __("Nothing to do since {0}", [this.date(since)]),
			},
			{
				label: __("Waiting to Be Sent"),
				value: waiting,
				caption: __("Sent automatically"),
				onclick: () => frappe.set_route("List", "FBR Queue", { company, status: "Pending" }),
			},
			{
				label: __("Accepted This Month"),
				value: month.invoices,
				caption: __("Sales of {0}", [this.money(month.value)]),
				onclick: () =>
					frappe.set_route("query-report", "FBR Invoice Status", {
						...period,
						fbr_status: "Valid",
					}),
			},
			{
				label: __("Taxes This Month"),
				value: this.money(month.tax),
				caption: __("On accepted invoices"),
				onclick: () =>
					frappe.set_route("query-report", "FBR Sales Tax Report", {
						...period,
						fbr_status: "Valid",
					}),
			},
		];
		if (allowance) {
			cards.push({
				label: __("Left to Correct This Month"),
				value: this.money(allowance.left),
				caption: __("Of {0}, 10% of last month's sales", [this.money(allowance.limit)]),
			});
		}
		return cards;
	}

	// ------------------------------------------------------------ invoices

	get_key(row) {
		return `${row.doctype}/${row.name}`;
	}

	// Those that FBR may have already are only sent again on their own, after a warning.
	may_post(row) {
		return (
			(row.state !== "unconfirmed" || this.state === "unconfirmed") &&
			frappe.model.can_submit(row.doctype)
		);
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

	show_invoices() {
		const { counts, may_read_invoices, sees_all_invoices } = this.data;
		const title = __("Invoices FBR Does Not Have");
		const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
		if (this.state && !counts[this.state]) this.state = "";
		if (!may_read_invoices || !total) {
			const nothing = !may_read_invoices
				? { icon: "lock", title: __("Your roles do not let you read invoices.") }
				: sees_all_invoices
				? { icon: "circle-check", title: __("None. FBR has every invoice it should have.") }
				: { icon: "inbox", title: __("None that you may read.") };
			this.show_part("invoices", { title, content: fbr_e_invoicing.empty_state(nothing) });
			return;
		}
		const states = Object.entries(fbr_e_invoicing.Dashboard.STATES).filter(([state]) => counts[state]);
		const $filter = fbr_e_invoicing.choices({
			label: title,
			options: [
				{ label: __("All"), value: "", count: total },
				...states.map(([value, [label]]) => ({ label, value, count: counts[value] })),
			],
			value: this.state,
			on_change: (state) => {
				this.state = state;
				this.show_rows();
			},
		});
		this.show_part("invoices", {
			title,
			action: `<div class="fbr-post"></div>`,
			content: [
				$(`<div class="fbr-filter"></div>`).append($filter),
				`<div class="fbr-invoices"></div>`,
			],
		});
		this.show_rows();
	}

	show_rows() {
		const { counts, company, since } = this.data;
		const rows = this.get_shown_invoices();
		const may_post = rows.some((row) => this.may_post(row));
		const select_all = `<input type="checkbox" class="fbr-select-all" data-place="all"
			aria-label="${__("Select All")}">`;
		const $rows = this.$body.find(".fbr-invoices").html(
			fbr_e_invoicing.table(
				rows.map((row) => this.get_row(row)),
				{
					headings: [
						may_post ? select_all : "",
						__("Invoice"),
						__("Customer"),
						__("Amount"),
						__("FBR"),
					],
					numbers: [3],
				}
			)
		);
		const total = this.state
			? counts[this.state]
			: Object.values(counts).reduce((sum, count) => sum + count, 0);
		if (rows.length < total) {
			const report = {
				company,
				from_date: since,
				fbr_status: fbr_e_invoicing.Dashboard.STATUSES[this.state] || "",
				only_missing: 1,
			};
			$(`<div class="fbr-note"></div>`)
				.text(`${__("The {0} most urgent of {1}.", [rows.length, total])} `)
				.append(
					fbr_e_invoicing.link_to(["query-report", "FBR Invoice Status", report], __("Show All"))
				)
				.appendTo($rows);
		}
		this.show_selection();
	}

	get_row(row) {
		const [label, color] = fbr_e_invoicing.Dashboard.STATES[row.state];
		const key = this.get_key(row);
		const place = fbr_e_invoicing.escape(key);
		const amount = format_currency(row.base_grand_total, this.data.currency);
		return [
			this.may_post(row)
				? `<input type="checkbox" data-invoice="${place}" data-place="${place}"
					${this.selected.has(key) ? "checked" : ""}
					aria-label="${fbr_e_invoicing.escape(__("Select {0}", [row.name]))}">`
				: "",
			`${fbr_e_invoicing.link(row.doctype, row.name)}
			<div class="fbr-note">${this.date(row.posting_date)}</div>`,
			fbr_e_invoicing.escape(row.customer_name),
			fbr_e_invoicing.escape(amount),
			`${fbr_e_invoicing.badge(label, color)}
			<div>${fbr_e_invoicing.as_html(strip_html(cstr(row.message)))}</div>`,
		];
	}

	show_selection() {
		const rows = this.get_shown_invoices().filter((row) => this.may_post(row));
		const count = this.get_selected_invoices().length;
		const $post = this.$body.find(".fbr-post").empty();
		if (rows.length) {
			const label =
				this.state === "unconfirmed"
					? count
						? __("{0} Not in IRIS, Send Again", [count])
						: __("Not in IRIS, Send Again")
					: count
					? __("Post {0} to FBR", [count])
					: __("Post to FBR");
			fbr_e_invoicing
				.button({
					label,
					onclick: () => this.post_selected(),
					primary: true,
					disabled: !count,
				})
				.appendTo($post);
		}
		this.$body
			.find(".fbr-select-all")
			.prop({ checked: count && count === rows.length, indeterminate: count && count < rows.length });
	}

	// ------------------------------------------------------------ chart

	show_trend() {
		if (!this.data.may_read_invoices) return this.show_part("trend");
		const { dates, accepted, missing } = this.data.trend;
		const sum = (counts) => counts.reduce((total, count) => total + count, 0);
		const title = __("The Last {0} Days", [dates.length]);
		if (!sum(accepted) && !sum(missing)) {
			const nothing = { icon: "chart-column", title: __("No invoices.") };
			this.show_part("trend", { title, content: fbr_e_invoicing.empty_state(nothing) });
			return;
		}
		const data = {
			labels: dates.map((date) => moment(date).format("D MMM")),
			datasets: [
				{ name: __("Accepted"), values: accepted },
				{ name: __("Not at FBR"), values: missing },
			],
		};
		this.$chart = this.$chart || $(`<div class="fbr-chart" role="img"></div>`);
		this.$chart.attr(
			"aria-label",
			__("{0} invoices accepted by FBR, {1} not at FBR", [sum(accepted), sum(missing)])
		);
		const period = { company: this.company, from_date: dates[0], to_date: dates[dates.length - 1] };
		this.show_part("trend", {
			title,
			action: fbr_e_invoicing.button({
				label: __("Open Report"),
				route: ["query-report", "FBR Invoice Status", period],
			}),
			content: this.$chart,
		});
		if (this.chart) return this.chart.update(data);
		this.chart = fbr_e_invoicing.chart(this.$chart[0], {
			type: "bar",
			data,
			// Told apart by people who are color blind, on light and on dark.
			colors: ["blue", "orange"],
			height: 240,
			barOptions: { stacked: 1 },
			axisOptions: { xIsSeries: 1 },
		});
	}

	// ------------------------------------------------------------ side

	show_steps() {
		const { steps, production } = this.data;
		if (steps.every((step) => step.done)) return this.show_part("steps");
		const $steps = $(`<div class="fbr-stack"></div>`);
		this.show_part("steps", {
			title: production ? __("Still to Do") : __("Set Up FBR Digital Invoicing"),
			content: $steps,
		});
		fbr_e_invoicing.show_steps($steps, steps, production);
	}

	// What is due next at FBR or a province.
	show_deadlines() {
		const { deadlines, company } = this.data;
		if (!deadlines) return this.show_part("deadlines");
		const title = __("Tax Deadlines");
		if (!deadlines.tracked) {
			const text = __("Get a list of what is due at FBR, and a reminder before each date. {0}");
			const link = fbr_e_invoicing.link_to(["Form", "Company", company], __("Turn It On"));
			const [before, after] = text.split("{0}");
			this.show_part("deadlines", {
				title,
				content: $(`<p class="fbr-note"></p>`).append(document.createTextNode(before), link, after),
			});
			return;
		}
		if (!deadlines.rows.length) {
			const nothing = { icon: "circle-check", title: __("Nothing is due soon.") };
			this.show_part("deadlines", { title, content: fbr_e_invoicing.empty_state(nothing) });
			return;
		}
		const rows = deadlines.rows.map((row) => {
			const link = fbr_e_invoicing.link_to(row.route || ["Form", "Tax Deadline", row.name], row.title);
			return [
				`${link.prop("outerHTML")}<div class="fbr-note">${this.date(row.due_date)}</div>`,
				this.get_time_left(row.days),
			];
		});
		this.show_part("deadlines", {
			title,
			action: fbr_e_invoicing.button({
				label: __("Calendar"),
				route: ["List", "Tax Deadline", "Calendar", "default", { company }],
			}),
			content: fbr_e_invoicing.table(rows, { numbers: [1] }),
		});
	}

	get_time_left(days) {
		if (days < 0) return fbr_e_invoicing.badge(__("Overdue"), "red");
		if (days === 0) return fbr_e_invoicing.badge(__("Today"), "orange");
		if (days === 1) return fbr_e_invoicing.badge(__("Tomorrow"), "orange");
		return fbr_e_invoicing.badge(__("In {0} days", [days]), days <= 7 ? "orange" : "gray");
	}

	// What FBR's test system has to accept before there is a Production Token.
	show_scenarios() {
		const { scenarios } = this.data;
		if (!scenarios) return this.show_part("scenarios");
		const { rows, has_activities, is_sending, may_send } = scenarios;
		const required = rows.filter((row) => row.required);
		const accepted = required.filter((row) => row.accepted).length;
		const rejected = required.filter((row) => !row.accepted && row.status === "Rejected").length;
		const is_done = accepted === required.length;
		let button = null;
		if (is_done) {
			button = {
				label: __("Print"),
				onclick: () => fbr_e_invoicing.print_declaration(this.company),
			};
		} else if (may_send && !is_sending) {
			button = { label: __("Run the Tests"), onclick: () => this.run_tests() };
		}
		let note = has_activities
			? __("The app sends FBR's own examples, so there is nothing to enter.")
			: __(
					"These are all of them. Choose the Business Activity on the FBR tab of the Company, and only those that FBR wants to see are left."
			  );
		if (is_done)
			note = __("All of them are accepted. Print them as evidence for your licensed integrator.");
		if (is_sending) note = __("They are being sent to FBR's test system.");
		const table = rows.map((row) => [
			row.test
				? fbr_e_invoicing.link("FBR Scenario Test", row.test, row.scenario)
				: fbr_e_invoicing.escape(row.scenario),
			fbr_e_invoicing.escape(row.title),
			this.get_test_badge(row),
		]);
		this.show_part("scenarios", {
			title: __("FBR's Test Cases"),
			action: button && fbr_e_invoicing.button(button),
			content: `<p class="fbr-note">${note}</p>
			<details>
				<summary>${
					rejected
						? __("{0} of {1} accepted, {2} rejected", [accepted, required.length, rejected])
						: __("{0} of {1} accepted", [accepted, required.length])
				}</summary>
				${fbr_e_invoicing.table(table)}
			</details>`,
		});
	}

	get_test_badge({ accepted, status }) {
		if (accepted) return fbr_e_invoicing.badge(__("Accepted"), "green");
		const color = fbr_e_invoicing.Dashboard.TEST_COLORS[status];
		return color ? fbr_e_invoicing.badge(__(status), color) : "";
	}

	async run_tests() {
		await fbr_e_invoicing.call("fbr_scenarios.send_tests", { company: this.company }, __("Preparing..."));
		this.refresh();
	}

	// What to look at before the sales tax return of last month is filed.
	show_return() {
		const { tax_return } = this.data;
		if (!tax_return?.checks.length) return this.show_part("tax_return");
		const states = { done: "done", open: "check", missing: "open" };
		const from_date = tax_return.from_date;
		const withheld = tax_return.withheld && {
			company: this.company,
			from_date,
			to_date: moment(from_date).endOf("month").format(frappe.defaultDateFormat),
			only_withheld: 1,
		};
		this.show_part("tax_return", {
			title: __("Sales Tax Return for {0}", [moment(from_date).format("MMMM YYYY")]),
			content: [
				fbr_e_invoicing.checklist(
					tax_return.checks.map(({ text, state, route }) => ({
						title: text,
						state: states[state],
						route,
					}))
				),
				withheld &&
					$(`<p class="fbr-note"></p>`).append(
						`${__("Pay with it what was withheld from suppliers:")} `,
						fbr_e_invoicing.link_to(
							["query-report", "FBR Input Tax Report", withheld],
							this.money(tax_return.withheld)
						)
					),
			].filter(Boolean),
		});
	}

	show_closing() {
		const { closing } = this.data;
		if (!closing) return this.show_part("closing");
		this.show_part("closing", {
			title: __("Last Daily Closing"),
			content: $(`<div class="fbr-buttons"></div>`).append(
				fbr_e_invoicing.link_to(["Form", "FBR Closing", closing.name], this.date(closing.from_date)),
				fbr_e_invoicing.badge(__(closing.result), closing.result === "Balanced" ? "green" : "orange")
			),
		});
	}
};

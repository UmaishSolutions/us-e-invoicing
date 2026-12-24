// How this app looks: with the parts that Frappe has for plain scripts, `frappe.ui.badge` and so on.
//
// They came in the course of version 16. Its first releases lack them, and get older classes that do
// the same job. That is only decided here: everything else in this app calls these functions.
frappe.provide("fbr_e_invoicing");

Object.assign(fbr_e_invoicing, {
	escape(text) {
		return frappe.utils.escape_html(cstr(text));
	},

	// A short label. `color`: green, red, orange, blue or gray.
	badge(label, color = "gray") {
		if (frappe.ui.badge) return frappe.ui.badge.html({ label, theme: color });
		return `<span class="indicator-pill no-indicator-dot whitespace-nowrap ${color}">${fbr_e_invoicing.escape(
			label
		)}</span>`;
	},

	// {label, onclick or route, primary, disabled}. At most one button on the screen is primary.
	button({ label, onclick, route, primary, disabled }) {
		const href = route && fbr_e_invoicing.url(route);
		if (frappe.ui.button) {
			const variant = primary ? "solid" : "subtle";
			return frappe.ui.button({ label, onclick, href, variant, disabled });
		}
		return $(href ? `<a href="${fbr_e_invoicing.escape(href)}"></a>` : `<button type="button"></button>`)
			.addClass(`btn btn-sm ${primary ? "btn-primary" : "btn-default"}`)
			.prop("disabled", Boolean(disabled))
			.text(label)
			.on("click", onclick);
	},

	// A sentence that needs to be known, and the place where it is settled.
	alert({ text, color, route }) {
		if (frappe.ui.alert) {
			return frappe.ui.alert({
				title: text,
				theme: { red: "red", orange: "yellow", green: "green", blue: "blue" }[color],
				primary_action: route && { label: __("Open"), href: fbr_e_invoicing.url(route) },
			});
		}
		const $alert = $(`<div class="form-message" role="alert"></div>`).addClass(color).text(text);
		return route ? $alert.append(" ", fbr_e_invoicing.link_to(route, __("Open"))) : $alert;
	},

	// Instead of a list or a chart with nothing in it.
	empty_state({ icon, title, text, action }) {
		if (frappe.ui.empty_state) {
			return frappe.ui.empty_state({ icon, title, description: text, actions: action ? [action] : [] });
		}
		const $empty = $(`<div class="text-center text-muted p-4"></div>`);
		$("<div></div>").text(title).appendTo($empty);
		if (text) $("<div></div>").text(text).appendTo($empty);
		if (action) fbr_e_invoicing.button(action).addClass("mt-3").appendTo($empty);
		return $empty;
	},

	// Cards with one figure each: [{label, value, caption, icon, onclick, loading}]
	async stat_cards(items) {
		const files = ["desk_charts.bundle.js", "desk_charts.bundle.css"];
		if (!frappe.ui.stat_cards && files.every((file) => frappe.boot.assets_json?.[file])) {
			await frappe.require(files);
		}
		if (frappe.ui.stat_cards) return frappe.ui.stat_cards({ items });
		const $cards = $(`<div class="fbr-stat-cards"></div>`);
		for (const { label, value, caption, onclick, loading } of items) {
			const $card = $(onclick ? `<button type="button"></button>` : "<div></div>")
				.addClass("fbr-stat-card")
				.on("click", onclick)
				.appendTo($cards);
			for (const text of [label, loading ? "…" : value, loading ? "" : caption]) {
				$("<span></span>").text(text).appendTo($card);
			}
		}
		return $cards;
	},

	// One of a few choices: {label, options: [{label, value, count}], value, on_change}
	choices({ label, options, value, on_change }) {
		const count = (option) => $(`<span class="fbr-note"></span>`).text(option.count);
		if (frappe.ui.tab_buttons) {
			return frappe.ui.tab_buttons({
				label,
				value,
				on_change,
				options: options.map((option) => ({ ...option, suffix: count(option) })),
			});
		}
		const $group = $(`<div class="btn-group" role="group"></div>`).attr("aria-label", label);
		for (const option of options) {
			$(`<button type="button" class="btn btn-default btn-xs whitespace-nowrap"></button>`)
				.text(`${option.label} `)
				.append(count(option))
				.attr("aria-pressed", option.value === value)
				.toggleClass("active", option.value === value)
				.appendTo($group)
				.on("click", ({ currentTarget }) => {
					$group.children().removeClass("active").attr("aria-pressed", false);
					$(currentTarget).addClass("active").attr("aria-pressed", true);
					on_change(option.value);
				});
		}
		return $group;
	},

	// How many steps of several are done.
	progress(done, total) {
		const text = __("{0} of {1} steps are done.", [done, total]);
		if (!frappe.ui.Progress) return $(`<div class="fbr-note"></div>`).text(text);
		return new frappe.ui.Progress({
			label: text,
			value: (100 * done) / total,
			size: "md",
			intervals: true,
			interval_count: total,
		}).$el;
	},

	// `config` is one of frappe-charts, which the newer charts of Frappe understand as well.
	chart(element, config) {
		// Classic charts fail if they are updated while they move.
		config = { animate: 0, disableEntryAnimation: 1, ...config };
		return frappe.ui.chart ? frappe.ui.chart(element, config) : frappe.utils.make_chart(element, config);
	},

	// The address of a route such as ["List", "FBR Queue", {status: "Failed"}]
	url(route) {
		const parts = route.filter((part) => !$.isPlainObject(part));
		const filters = Object.entries(route.find((part) => $.isPlainObject(part)) || {})
			.filter(([, value]) => value !== null && value !== undefined)
			// ["is", "set"] and the like: desk reads them back from JSON.
			.map(([key, value]) => [key, typeof value === "object" ? JSON.stringify(value) : value]);
		const path = frappe.router.make_url(frappe.router.convert_from_standard_route(parts));
		return filters.length ? `${path}?${new URLSearchParams(filters)}` : path;
	},

	link_to(route, label) {
		return $("<a></a>").attr("href", fbr_e_invoicing.url(route)).text(label);
	},

	// Rows of cells that are HTML already. `numbers`: the columns that are aligned to the right.
	table(rows, { headings = [], numbers = [] } = {}) {
		const draw = (cells, tag) =>
			cells
				.map((cell, index) => {
					const align = numbers.includes(index) ? ` class="fbr-number"` : "";
					return `<${tag}${align}>${cell ?? ""}</${tag}>`;
				})
				.join("");
		const head = headings.length ? `<thead><tr>${draw(headings, "th")}</tr></thead>` : "";
		const body = rows.map((cells) => `<tr>${draw(cells, "td")}</tr>`).join("");
		return `<div class="fbr-table"><table>${head}<tbody>${body}</tbody></table></div>`;
	},

	// What is done, open, or worth a look: [{state, title, help, route, onclick}]
	checklist(rows) {
		const states = {
			done: ["circle-check", __("Done")],
			open: ["circle", __("To Do")],
			check: ["triangle-alert", __("Check")],
		};
		const $list = $(`<ul class="fbr-checklist"></ul>`);
		for (const { state, title, help, route, onclick } of rows) {
			const [icon, label] = states[state];
			const $row = $(`<li data-state="${state}">
				${frappe.utils.icon(icon, "sm")}<span class="sr-only">${label}</span>
				<div></div>
			</li>`).appendTo($list);
			const $link = fbr_e_invoicing.link_to(route, title).appendTo($row.children("div"));
			if (help) $(`<div class="fbr-note"></div>`).text(help).insertAfter($link);
			if (!onclick) continue;
			$link.on("click", (event) => {
				// With these keys the browser opens the address in a new tab.
				if (event.ctrlKey || event.metaKey || event.shiftKey) return;
				event.preventDefault();
				event.stopPropagation(); // Desk would follow the address as well
				onclick();
			});
		}
		return $list;
	},
});

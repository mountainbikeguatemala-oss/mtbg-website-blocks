"""Record sections: a record page (a booking, a departure, a work order) READS what modules have to show and PRESENTS
it, in one style: the module gives data, never markup. A model inherits ``mtbg.sections.mixin``; its page places the
widget ``mtbg_record_sections`` (``options="{'area': 'main'}"``) where its sections go; modules add theirs:

    _mtbg_record_sections()   [{key, title, count?, area?: 'main', sequence?, audience?, blocks: [block]}]  (super()
                              + theirs; count: a number shown beside the title; audience: a tag a suite may filter
                              on, see ``_mtbg_sections_shown``)

(Moved here from Tours Core 0.9.x, unchanged: Admin Look 19.0.0.4.0. Tours Core keeps its audiences, riders / bookers /
leads..., by extending ``_mtbg_sections_shown``.)

Blocks (all values already formatted, as text):

    figures    {items: [{label, value, level?, open?}]}        big numbers in a row
    facts      {items: [{label, value, level?, open?, url?}]}  label / value pairs (a level: drawn as a badge; ``open``
                                                                / ``url``: the value is a link, e.g. the invoice number)
    table      {title?, columns: [{key, label, kind?: text / money / status, align?}], rows: [{key: text or
                {text, level?, url?, open?}, _open?: {model, id, view?, page?}}], total?: {key: text}, empty?: text,
                summary?: true}   a row with _open: clicked, its record opens in a dialog (its own form, ``view``: a
                view id; ``page``: as a page of its own, with the breadcrumbs, e.g. a work order or a company that
                has a record page); a cell with a url: a link (tel:, mailto:, a page), with ``open`` ({model, id,
                page?}): a link to that record (e.g. the company in an expense's Vendor column); a link clicked does
                not open the row. ``summary``: the rows are lines of the record itself (e.g. its pay lines), not
                records, nothing to open; a row with ``_own``: the same for that row (e.g. a site contact the record itself
                keeps). Admin Look 19.0.0.5.1: every other row opens something
                A row's ``_actions`` (Admin Look 19.0.0.6.2): ``[{label, method, target: {model, id}, icon?,
                danger?, confirm?, yes?, no?, refused?}]``, small buttons at the row's end (on its card: at the card's
                foot) calling ``method`` of ``target`` (as a tile's link). ``confirm``: tapped, the row itself asks it
                ("Delete this quote? Yes · No"), never a popup; ``refused``: the button stays, tapped it says why in
                the row and nothing is called. An error the method raises is said in the row too, never a dialog.

    ``_mtbg_section_ref(record, page=False)`` gives the cell (or a fact's ``open``) linking a record, by its name.
    document   {url, title?}                                    a page framed (e.g. the invoice as the customer sees it)
    cards      {items: [{model, id, past?}], empty?: text}      record cards (each model's own card), a phone's width
                                                                each, side by side; past: drawn greyer, after a
                                                                "Past" line
    tiles      {items: [{title, status?: {text, level}, lines?: [text], figures?: [{label, value, level?}],
                open?: {model, id, view?}, links?: [{label, url?, copy?, open?, method?, target?, icon?}], past?}],
                empty?: text}                                   small cards made of data (e.g. an invoice): ``open`` its
                                                                record (a dialog; a link with ``open``: the same),
                                                                a link's url opens (``copy``: copied instead); a link
                                                                with ``method`` calls that public method of ``target``
                                                                ({model, id}: e.g. the tile's booking), as a button
    donut      {title?, total: text, total_label?: text, items: [{label, value: text, amount: number, tone?}],
                note?: text, empty?: text}                      a hollow round chart with its legend: a slice per
                                                                item, its length its share of the amounts (a negative
                                                                amount: no slice, still in the legend); tone: one of
                                                                the admin look's (blue, orange, green, purple, teal,
                                                                red, slate, grey), else in that order; the total in
                                                                the middle
    links      {items: [{label, section}]}                      jumps on the page to another section (its key),
                                                                e.g. a summary's "All bookings (5)"
    actions    {items: [{label, method, icon?, primary?, danger?}]}  buttons (danger: red, e.g. Cancel Booking): ``method`` a
                                                                public method of the record (an
                                                                action it returns opens; nothing: the page reloads)

A section's module switched off: its section is gone. The widget re-reads the sections when the record is saved.
"""
from odoo import _, api, models
from odoo.exceptions import UserError

BLOCK_TYPES = ('figures', 'facts', 'table', 'document', 'cards', 'tiles', 'links', 'actions', 'donut')
TONES = ('blue', 'orange', 'green', 'purple', 'teal', 'red', 'slate', 'grey')
LEVELS = ('success', 'warning', 'danger', 'info', 'muted')


class MtbgSectionsMixin(models.AbstractModel):
    _name = 'mtbg.sections.mixin'
    _description = 'Record sections'

    def _mtbg_record_sections(self):
        """The sections extensions give this record (to extend: super() + yours)."""
        self.ensure_one()
        return []

    def _mtbg_sections_shown(self, sections):
        """The sections shown on this record (to extend: e.g. by their ``audience``); all of them here."""
        self.ensure_one()
        return sections

    def _mtbg_clean_sections(self, area=None, keys=None):
        sections = []
        for section in self._mtbg_sections_shown(self._mtbg_record_sections()):
            if area and (section.get('area') or 'main') != area:
                continue
            if keys and section.get('key') not in keys:
                continue
            blocks = [b for b in section.get('blocks') or [] if b.get('type') in BLOCK_TYPES]
            if blocks:
                sections.append(dict(section, area=section.get('area') or 'main', blocks=blocks))
        sections.sort(key=lambda s: (s.get('sequence', 100), s['key']))
        return sections

    def mtbg_record_sections(self, area='main', keys=None):
        """The record's sections in ``area`` (``keys``: only those, e.g. an invoice page's invoice and payments), for
        the widget."""
        self.ensure_one()
        return self._mtbg_clean_sections(area, keys)

    def mtbg_section_call(self, method, target=None):
        """A section's button: only a method one of the record's sections offers. ``target`` ({model, id}): a tile
        link's or a table row's (``_actions``), called on that record (e.g. a contact's quote card: its booking), only
        as the tile or the row offers it."""
        self.ensure_one()
        if method.startswith('_'):
            raise UserError(_("This action is not available here."))
        sections = self._mtbg_clean_sections()
        if target:
            key = lambda item: (item.get('method'), (item.get('target') or {}).get('model'),
                                (item.get('target') or {}).get('id'))
            offered = {key(link) for section in sections for block in section['blocks'] if block['type'] == 'tiles'
                       for tile in block.get('items') or [] for link in tile.get('links') or [] if link.get('method')}
            # a table row's buttons (0.6.2), never one shown as refused
            offered |= {key(item) for section in sections for block in section['blocks'] if block['type'] == 'table'
                        for row in block.get('rows') or [] for item in row.get('_actions') or []
                        if item.get('method') and item.get('target') and not item.get('refused')}
            if (method, target.get('model'), target.get('id')) not in offered:
                raise UserError(_("This action is not available here."))
            record = self.env[target['model']].browse(target['id']).exists()
            if not record:
                raise UserError(_("This record is gone."))
            result = getattr(record, method)()
            return result if isinstance(result, dict) else False
        allowed = {item.get('method') for section in sections for block in section['blocks']
                   if block['type'] == 'actions' for item in block.get('items') or []}
        if method not in allowed:
            raise UserError(_("This action is not available here."))
        result = getattr(self, method)()
        return result if isinstance(result, dict) else False

    # ------------------------------------------------------------------
    # Helpers for the extensions' values
    # ------------------------------------------------------------------
    @api.model
    def _mtbg_section_ref(self, record, text=None, page=False):
        """A cell linking ``record`` (a link opening it; ``page``: as a page of its own): ``{text, open}``; nothing
        (an empty text) without a record."""
        if not record:
            return text or ''
        record = record[:1]
        target = {'model': record._name, 'id': record.id}
        if page:
            target['page'] = True
        return {'text': text if text is not None else (record.display_name or ''), 'open': target}

    def _mtbg_section_money(self, amount, currency):
        from odoo.tools import format_amount
        return format_amount(self.env, amount or 0.0, currency) if currency else f"{amount or 0:.2f}"

    @api.model
    def _mtbg_section_date(self, value):
        from odoo.tools.misc import format_date
        return format_date(self.env, value) if value else ''

    @api.model
    def _mtbg_section_choice(self, record, field_name):
        """A selection field's label."""
        field = record._fields[field_name]
        return dict(field._description_selection(self.env)).get(record[field_name], '') if record[field_name] else ''

    @api.model
    def _mtbg_section_donut(self, parts, total, currency=None, total_label='', title='', note='', empty=''):
        """A donut block from ``parts`` [(label, amount, tone?)]: the amounts (numbers) and ``total`` (a number, or a
        text as it is) shown as money in ``currency`` (default: the company's)."""
        currency = currency or self.env.company.currency_id
        money = lambda amount: self._mtbg_section_money(amount, currency)
        items = []
        for index, part in enumerate(parts):
            label, amount = part[0], part[1] or 0.0
            tone = part[2] if len(part) > 2 and part[2] in TONES else TONES[index % len(TONES)]
            items.append({'label': label, 'value': money(amount), 'amount': amount, 'tone': tone})
        block = {'type': 'donut', 'items': items, 'total': money(total) if isinstance(total, (int, float)) else total}
        for key, value in (('title', title), ('total_label', total_label), ('note', note), ('empty', empty)):
            if value:
                block[key] = value
        return block

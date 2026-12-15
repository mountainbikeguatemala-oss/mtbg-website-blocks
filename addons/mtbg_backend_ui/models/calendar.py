"""The operations calendar: one calendar, its layers broadcast by the installed extensions (calendar feeds).

(Admin Look 19.0.0.5.0: moved here from Tours Core, unchanged, so any site has it: the models ``mtbg.calendar.layer``,
``mtbg.calendar``, ``mtbg.calendar.entry``, the view type ``mtbg_operations_calendar`` and its panels. The layers'
groups and their order are a suite's: ``mtbg.calendar.layer._mtbg_calendar_groups()``.)

**The wiring protocol.** An extension broadcasts a feed by overriding ``_mtbg_calendar_feeds`` on its own model
(declared on every model by Core, returning ``[]``) and adding its feed specs to ``super()``'s::

    class MtbgTourDeparture(models.Model):
        _inherit = 'mtbg.tour.departure'

        def _mtbg_calendar_feeds(self):
            return super()._mtbg_calendar_feeds() + [{
                'code': 'departures', 'name': self.env._("Tour Departures"), 'group': 'tours',
                'date_start': 'start_date', 'date_stop': 'end_date', 'domain': [('state', '!=', 'cancelled')],
            }]

Core finds every model that broadcasts, never imports them: a feed comes and goes with its extension. Keys of a spec:

* ``code`` (required, unique), ``name`` (the layer's label), ``group`` (one of ``_mtbg_calendar_groups()``, e.g. Tours'
  ``tours``, ``bookings``, ``staffing``, ``equipment``, ``availability``, ``alerts``, or any word), ``color`` (hex), ``icon`` (Font Awesome), ``sequence``,
  ``default`` (shown until someone hides it; True if left out), ``style`` (``hatched``: a blackout's look)
* records of the model: ``date_start``, ``date_stop`` (Date or Datetime fields, dotted paths allowed), ``domain``,
  ``title`` (a field or a method of the record; ``display_name`` if left out), ``detail`` (a field or a method),
  ``open`` (a method of the record giving the action; else the record's ``_mtbg_calendar_open``, its form),
  ``row`` (a field or a method: the entry's row on the timeline, e.g. the person or the vehicle; entries without one
  share their layer's rows), ``exclusive`` (True: a row is one person or unit, who cannot be in two places a day:
  the timeline flags a row booked twice)
* or computed events: ``events``, a method of the model called as ``method(spec, date_from, date_to)`` that returns
  dicts ``{key, title, start, stop, all_day, detail, row, color, res_model, res_id}`` (or ``action``:
  ``{res_model, res_id}`` / ``{res_model, domain, name}`` instead of ``res_model``/``res_id``)

Each feed gets a layer (``mtbg.calendar.layer``): its colour, order and who sees it are settings; everyone switches
layers on and off for themselves on the calendar.
"""
from datetime import datetime, time

from odoo import api, fields, models, tools
from odoo.exceptions import AccessError, UserError

DEFAULT_COLOR = '#6c757d'


class Base(models.AbstractModel):
    _inherit = 'base'

    def _mtbg_calendar_feeds(self):
        """The calendar feeds this model broadcasts (see ``mtbg_backend_ui/models/calendar.py``)."""
        return []

    def _mtbg_calendar_open(self):
        """What a calendar entry of this record opens: its form, unless the model says otherwise."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [[False, 'form']], 'target': 'current'}


class MtbgCalendarLayer(models.Model):
    _name = 'mtbg.calendar.layer'
    _description = 'Operations calendar layer'
    _order = 'group_sequence, sequence, id'

    code = fields.Char(required=True, readonly=True, help="The feed it shows (the extension's spec)")
    name = fields.Char(required=True, translate=True)
    group = fields.Char(readonly=True, help="Where it sits in the calendar's Layers")
    group_sequence = fields.Integer(compute='_compute_group_sequence', store=True)
    model = fields.Char(readonly=True, help="The model that broadcasts it")
    sequence = fields.Integer(default=10)
    color = fields.Char(default=DEFAULT_COLOR, help="Colour of its entries (hex, e.g. #2e7d32)")
    icon = fields.Char(default='fa-calendar')
    active = fields.Boolean(default=True, help="Switched off, nobody sees it")
    shown_default = fields.Boolean(string='On by Default', default=True,
                                   help="Shown to everyone until they switch it off")
    user_ids = fields.Many2many('res.users', 'mtbg_calendar_layer_user_rel', 'layer_id', 'user_id',
                                string='Shown To', domain=[('share', '=', False)],
                                help="Only these people see it (nobody chosen: everyone)")
    toggled_user_ids = fields.Many2many('res.users', 'mtbg_calendar_layer_toggled_rel', 'layer_id', 'user_id',
                                        help="People who switched it the other way round from its default")
    ready = fields.Boolean(compute='_compute_ready', help="Its extension is installed")

    _code_uniq = models.Constraint('UNIQUE(code)', 'Each layer has its own code.')

    @api.model
    def _mtbg_calendar_groups(self):
        """[(code, label)]: the layers' groups in their order on the calendar (a suite adds its own; a group not
        listed comes after them, its code as its label)."""
        return []

    @api.depends('group')
    def _compute_group_sequence(self):
        groups = self._mtbg_calendar_groups()
        order = {code: i for i, (code, _label) in enumerate(groups)}
        for rec in self:
            rec.group_sequence = order.get(rec.group, len(groups))

    def _compute_ready(self):
        specs = self._mtbg_feed_specs()
        for rec in self:
            rec.ready = rec.code in specs

    # ------------------------------------------------------------------ discovery

    @api.model
    @tools.ormcache()
    def _mtbg_feed_models(self):
        """Names of the models that broadcast feeds (they override ``_mtbg_calendar_feeds``)."""
        own = Base._mtbg_calendar_feeds
        return tuple(sorted(name for name in self.env.registry
                            if getattr(type(self.env[name]), '_mtbg_calendar_feeds', own) is not own))

    @api.model
    def _mtbg_feed_specs(self):
        """{code: spec} of every installed feed (``model`` added); the first model to declare a code wins."""
        specs = {}
        for name in self._mtbg_feed_models():
            for spec in self.env[name]._mtbg_calendar_feeds() or []:
                if spec.get('code') and spec['code'] not in specs:
                    specs[spec['code']] = dict(spec, model=name)
        return specs

    @api.model
    def _mtbg_sync(self):
        """A layer for each installed feed (new feeds get one with the spec's name and colour)."""
        specs = self._mtbg_feed_specs()
        known = set(self.sudo().with_context(active_test=False).search([]).mapped('code'))
        new = [{'code': code, 'name': spec.get('name') or code, 'group': spec.get('group') or 'tours',
                'model': spec['model'], 'color': spec.get('color') or DEFAULT_COLOR,
                'icon': spec.get('icon') or 'fa-calendar', 'sequence': spec.get('sequence', 10),
                'shown_default': spec.get('default', True)}
               for code, spec in specs.items() if code not in known]
        if new:
            self.sudo().create(new)
        return specs

    def _mtbg_visible_to(self, user):
        """Layers of ``self`` this user may see (switched on for everyone, and shown to them)."""
        return self.filtered(lambda l: l.active and (not l.user_ids or user in l.user_ids))

    def _mtbg_is_on(self, user):
        self.ensure_one()
        return self.shown_default != (user in self.with_context(active_test=False).toggled_user_ids)


class MtbgCalendar(models.AbstractModel):
    """What the operations calendar asks for: its layers, the entries of the shown ones, what an entry opens."""
    _name = 'mtbg.calendar'
    _description = 'Operations calendar'

    @api.model
    def mtbg_get_layers(self):
        """[{code, name, group, group_name, color, icon, on}] of the layers this user sees, in order."""
        Layer = self.env['mtbg.calendar.layer']
        specs = Layer._mtbg_sync()
        labels = dict(Layer._mtbg_calendar_groups())
        layers = Layer.sudo().search([('code', 'in', list(specs))])._mtbg_visible_to(self.env.user)
        return [{'code': l.code, 'name': l.name, 'group': l.group,
                 'group_name': labels[l.group] if l.group in labels else (l.group or '').title(),
                 'color': l.color or DEFAULT_COLOR, 'icon': l.icon, 'on': l._mtbg_is_on(self.env.user),
                 'exclusive': bool(specs[l.code].get('exclusive'))}
                for l in layers]

    @api.model
    def mtbg_set_layers(self, codes, on):
        """Switch these layers on or off for the current user."""
        user = self.env.user
        for layer in self.env['mtbg.calendar.layer'].sudo().search([('code', 'in', list(codes))]):
            if layer._mtbg_is_on(user) != bool(on):
                toggled = user in layer.with_context(active_test=False).toggled_user_ids
                layer.toggled_user_ids = [(3 if toggled else 4, user.id)]
        return True

    @api.model
    def mtbg_get_events(self, date_from, date_to, codes=None, search=None):
        """Entries of the given layers (those switched on when ``codes`` is None) between two days (inclusive).

        :param search: words every entry's title or detail contains (the search bar's)
        """
        Layer = self.env['mtbg.calendar.layer']
        specs = Layer._mtbg_sync()
        layers = Layer.sudo().search([('code', 'in', list(specs))])._mtbg_visible_to(self.env.user)
        if codes is None:
            layers = layers.filtered(lambda l: l._mtbg_is_on(self.env.user))
        else:
            layers = layers.filtered(lambda l: l.code in codes)
        date_from, date_to = fields.Date.to_date(date_from), fields.Date.to_date(date_to)
        words = [w.lower() for w in (search or []) if w]
        events = []
        for layer in layers:
            spec = specs[layer.code]
            try:
                found = self._mtbg_feed_events(spec, date_from, date_to)
            except AccessError:
                continue  # a feed this user may not read: not shown
            for event in found:
                event.setdefault('color', layer.color or DEFAULT_COLOR)
                event.update(code=layer.code, layer=layer.name, icon=event.get('icon') or layer.icon,
                             style=event.get('style') or spec.get('style') or False)
                if words:
                    text = f"{event.get('title') or ''} {event.get('detail') or ''}".lower()
                    if not all(w in text for w in words):
                        continue
                events.append(event)
        for i, event in enumerate(events, 1):
            event['id'] = i
        return events

    @api.model
    def _mtbg_feed_events(self, spec, date_from, date_to):
        Model = self.env[spec['model']]
        if spec.get('events'):
            events = getattr(Model, spec['events'])(spec, date_from, date_to) or []
            return [self._mtbg_normalize(dict(e)) for e in events]
        start, stop = spec['date_start'], spec.get('date_stop') or spec['date_start']
        is_datetime = self._mtbg_field(Model, start).type == 'datetime'
        low, high = ((datetime.combine(date_from, time.min), datetime.combine(date_to, time.max))
                     if is_datetime else (date_from, date_to))
        domain = list(spec.get('domain') or []) + [(start, '!=', False), (start, '<=', high), '|',
                                                   (stop, '>=', low), '&', (stop, '=', False), (start, '>=', low)]
        events = []
        for rec in Model.search(domain, order=f"{start.split('.')[0]}, id"):
            begin = self._mtbg_value(rec, start)
            end = self._mtbg_value(rec, stop) or begin
            events.append(self._mtbg_normalize({
                'key': f"{rec._name}:{rec.id}", 'title': self._mtbg_text(rec, spec.get('title')) or rec.display_name,
                'detail': self._mtbg_text(rec, spec.get('detail')) if spec.get('detail') else '',
                'row': self._mtbg_text(rec, spec.get('row')) if spec.get('row') else '',
                'start': begin, 'stop': end, 'all_day': not is_datetime,
                'res_model': rec._name, 'res_id': rec.id}))
        return events

    @api.model
    def _mtbg_normalize(self, event):
        """Days as 'YYYY-MM-DD' (all day), times as UTC 'YYYY-MM-DD HH:MM:SS'; a stop before its start is the start."""
        start, stop = event.get('start'), event.get('stop') or event.get('start')
        all_day = event.get('all_day', not isinstance(start, datetime))
        if all_day:
            start, stop = fields.Date.to_date(start), fields.Date.to_date(stop)
            convert = fields.Date.to_string
        else:
            start, stop = fields.Datetime.to_datetime(start), fields.Datetime.to_datetime(stop)
            convert = fields.Datetime.to_string
        if stop < start:
            stop = start
        event.update(start=convert(start), stop=convert(stop), all_day=all_day,
                     title=event.get('title') or '', detail=event.get('detail') or '', row=event.get('row') or '')
        return event

    @api.model
    def _mtbg_field(self, Model, path):
        field = None
        for name in path.split('.'):
            field = Model._fields[name]
            if field.relational:
                Model = self.env[field.comodel_name]
        return field

    @api.model
    def _mtbg_value(self, rec, path):
        value = rec
        for name in path.split('.'):
            value = value[name] if value else False
        return value

    @api.model
    def _mtbg_text(self, rec, attr):
        """A field's value (a record's name) or what a method of the record says."""
        if not attr:
            return ''
        if '.' in attr or attr in rec._fields:
            value = self._mtbg_value(rec, attr)
            if isinstance(value, models.BaseModel):
                return ', '.join(value.mapped('display_name'))
            return '' if value is False or value is None else str(value)
        return getattr(rec, attr)() or ''

    @api.model
    def mtbg_open_event(self, code, target):
        """The action of an entry: ``target`` is its ``{res_model, res_id}`` or ``{res_model, domain, name}``."""
        spec = self.env['mtbg.calendar.layer']._mtbg_feed_specs().get(code)
        if not spec or not target or not target.get('res_model'):
            raise UserError(self.env._("This entry opens nothing."))
        if target.get('res_id'):
            rec = self.env[target['res_model']].browse(target['res_id']).exists()
            if not rec:
                raise UserError(self.env._("This record is gone."))
            if spec.get('open') and rec._name == spec['model']:
                return getattr(rec, spec['open'])()
            return rec._mtbg_calendar_open()
        return {'type': 'ir.actions.act_window', 'res_model': target['res_model'], 'name': target.get('name'),
                'domain': target.get('domain') or [], 'views': [[False, 'list'], [False, 'form']],
                'target': 'current'}


class MtbgCalendarEntry(models.AbstractModel):
    """The fields of an operations calendar entry, for the calendar view (its entries come from ``mtbg.calendar``)."""
    _name = 'mtbg.calendar.entry'
    _description = 'Operations calendar entry'

    name = fields.Char(string='Title', readonly=True)
    start = fields.Datetime(readonly=True)
    stop = fields.Datetime(readonly=True)
    all_day = fields.Boolean(readonly=True)
    color = fields.Char(readonly=True)
    layer = fields.Char(readonly=True)
    detail = fields.Char(readonly=True)

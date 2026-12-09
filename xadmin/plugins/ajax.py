# coding=utf-8
from collections import OrderedDict

from django.forms.utils import ErrorDict
from django.utils.encoding import force_str
from django.utils.html import escape

from xadmin.sites import site
from xadmin.util import is_ajax
from xadmin.views import BaseAdminPlugin, ListAdminView, ModelFormAdminView, DetailAdminView

NON_FIELD_ERRORS = '__all__'


class BaseAjaxPlugin(BaseAdminPlugin):

	def init_request(self, *args, **kwargs):
		return bool(is_ajax(self.request) or self.request.GET.get('_ajax'))


class AjaxListPlugin(BaseAjaxPlugin):

	def get_list_display(self, list_display):
		"""Narrow the served columns to a subset of what the admin declares.

		This is a filter_hook, so whatever it returns REPLACES the view's list_display
		and the result cells are built from it. Returning the caller's ?_fields= list
		verbatim therefore let any request name any column of the model: measured on the
		host project, `?_format=json&_ajax=1&_fields=password` served every user's
		password hash, and `is_superuser`, to anyone holding nothing but `view`
		permission -- ListAdminView only checks has_view_permission(). See #7369.

		An unknown name was the second half of the same defect: it reached
		`getattr(self.model, field_name)` in views/list.py and raised AttributeError, so
		the parameter was also a one-GET denial of service.

		Intersecting fixes both. It costs no functionality: nothing in this package or
		in the host project builds a ?_fields= query -- the only reference anywhere is
		this read -- and a caller legitimately asking for fewer of the declared columns
		still gets exactly those.
		"""
		requested = [field.strip() for field in self.request.GET.get('_fields', "").split(",")
		             if field.strip() != ""]
		if not requested:
			return list_display

		declared = set(list_display)
		selected = [field for field in requested if field in declared]
		# An empty intersection means the caller asked only for things the admin does not
		# expose. Fall back to the declared columns rather than serving an empty
		# changelist, which would look like "no data" instead of "no such column".
		return selected or list_display

	def get_result_list(self, response):
		av = self.admin_view
		base_fields = self.get_list_display(av.base_list_display)
		headers = dict([(c.field_name, force_str(c.text)) for c in av.result_headers(
		).cells if c.field_name in base_fields])

		objects = [dict([(o.field_name, escape(str(o.value))) for i, o in
		                 enumerate(filter(lambda c: c.field_name in base_fields, r.cells))])
		           for r in av.results()]

		return self.render_response(
			{'headers': headers, 'objects': objects, 'total_count': av.result_count,
			 'has_more': av.has_more, 'page_num': av.page_num})


class JsonErrorDict(ErrorDict):

	def __init__(self, errors, form):
		super(JsonErrorDict, self).__init__(errors)
		self.form = form

	def as_json(self, **kwargs):
		if not self:
			return u''
		return [{'id': self.form[k].auto_id if k != NON_FIELD_ERRORS else NON_FIELD_ERRORS, 'name': k, 'errors': v} for
		        k, v in self.items()]


class AjaxFormPlugin(BaseAjaxPlugin):

	def post_response(self, __):
		new_obj = self.admin_view.new_obj
		return self.render_response({
			'result': 'success',
			'obj_id': new_obj.pk,
			'obj_repr': str(new_obj),
			'change_url': self.admin_view.model_admin_url('change', new_obj.pk),
			'detail_url': self.admin_view.model_admin_url('detail', new_obj.pk)
		})

	def get_response(self, __):
		if self.request.method.lower() != 'post':
			return __()

		# chegar aqui num POST significa que a view não gravou nada (``ModelFormAdminView.post`` só grava
		# com ``valid_forms()``, edit.py:334-348): o ``success`` sem olhar os inlines fazia quem enviava, e o
		# diálogo do botão "+", achar que o registro foi criado quando um inline reprovava (#9544)
		form = self.admin_view.form_obj
		errors = []
		if not form.is_valid():
			errors.extend(JsonErrorDict(form.errors, form).as_json() or [])
		errors.extend(self._inline_errors())

		if errors:
			return self.render_response({'result': 'error', 'errors': errors})
		return self.render_response({'result': 'success'})

	def _inline_errors(self):
		"""Erros dos inlines ligados ao POST (``InlineFormsetPlugin.instance_forms``, inline.py:538-550).

		O erro de campo sai com o ``id`` do input desenhado (o que o JS do diálogo procura); o erro do
		conjunto (controle ausente, mínimo de linhas) sai sem campo, como o do formulário principal. A
		linha marcada para exclusão fica de fora, como o Django a deixa fora da validade do conjunto
		(django/forms/formsets.py:429-432).
		"""
		errors = []
		for formset in getattr(self.admin_view, 'formsets', None) or ():
			if not formset.is_bound:
				continue
			# o conjunto é validado aqui, antes de ler as linhas (o controle ausente só aparece depois disso)
			non_form_errors = formset.non_form_errors()
			for row in formset.forms:
				if formset.can_delete and formset._should_delete_form(row):
					continue
				errors.extend(JsonErrorDict(row.errors, row).as_json() or [])
			if non_form_errors:
				errors.append({'id': NON_FIELD_ERRORS, 'name': NON_FIELD_ERRORS, 'errors': non_form_errors})
		return errors


class AjaxDetailPlugin(BaseAjaxPlugin):

	def get_response(self, __):
		if self.request.GET.get('_format') == 'html':
			self.admin_view.detail_template = 'xadmin/views/quick_detail.html'
			return __()

		form = self.admin_view.form_obj
		layout = form.helper.layout

		results = []

		for p, f in layout.get_field_names():
			result = self.admin_view.get_field_result(f)
			results.append((result.label, result.val))

		return self.render_response(OrderedDict(results))


site.register_plugin(AjaxListPlugin, ListAdminView)
site.register_plugin(AjaxFormPlugin, ModelFormAdminView)
site.register_plugin(AjaxDetailPlugin, DetailAdminView)

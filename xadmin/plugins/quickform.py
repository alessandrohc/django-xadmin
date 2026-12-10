# coding=utf-8
import copy
import hashlib
import re
import time
import urllib.parse

from django import forms
from django.db import models
from django.forms.models import modelform_factory
from django.template.loader import render_to_string
from django.utils.encoding import force_bytes
from django.utils.functional import cached_property
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.core.exceptions import FieldDoesNotExist

from xadmin.filters import SEARCH_VAR
from xadmin.layout import Layout
from xadmin.sites import site
from xadmin.util import get_model_from_relation, is_ajax, vendor
from xadmin.views import BaseAdminPlugin, CreateAdminView, ModelFormAdminView

QUICKFORM_0_VAR = "_qfrm0"


class QuickFormPrefix:
	"""Generates a prefix + md5 hash (based on time) that avoids conflict with main form ids"""

	def __init__(self, name, length=None):
		self.name = name
		self.regex = re.compile(rf"({re.escape(name)}-[a-z0-9]+)")
		self.regex_generic = re.compile(r'(\w+[-_]\d+)-\w+$')
		self.length = length if length else 5

	@cached_property
	def hash(self):
		"""hash prefix"""
		hs = hashlib.md5(force_bytes(time.time()))
		return f"{self.name}-{hs.hexdigest()[:self.length]}"

	def resolve(self, data):
		"""Finds the prefix of a form's data"""
		for key in data:
			match = self.regex.match(key)
			if match:
				return match.groups()[0]
		else:
			for key in data:
				match = self.regex_generic.match(key)
				if match:
					return match.groups()[0]

	def clean(self, fields):
		"""Remove prefixes from the form field"""
		prefix = self.resolve(fields)
		if prefix is None:
			return fields
		return [f.replace(prefix, "").lstrip("-") for f in fields]

	def __str__(self):
		return self.hash


class QuickFormPlugin(BaseAdminPlugin):

	def init_request(self, *args, **kwargs):
		self.request_params = self.request.GET
		return bool(self.request.method == 'GET' and
		            self.request_params.get(SEARCH_VAR) is None and
		            self.request_params.get(QUICKFORM_0_VAR) is None and
		            is_ajax(self.request) or
		            self.request_params.get('_ajax'))

	def setup(self, *args, **kwargs):
		self.admin_view.add_form_template = 'xadmin/views/quick_form.html'
		self.admin_view.change_form_template = 'xadmin/views/quick_form.html'
		self.prefix = QuickFormPrefix(f'quickform-{self.opts.app_label}-{self.opts.model_name}')

	@property
	def is_field_post(self):
		"""Envio (POST) com `_field`: o ramo que só pode gravar o que a tela normal grava (#9455)."""
		return self.request.method == 'POST' and '_field' in self.request_params

	def get_requested_fields(self):
		"""Nomes do `_field`, sem o prefixo do formulário rápido."""
		return self.prefix.clean(self.request_params['_field'].split(','))

	def get_model_form(self, __, **kwargs):
		if self.is_field_post:
			# o formulário normal da tela, inteiro, como a cadeia o monta para quem envia; a poda vem depois
			# de construído (instance_forms), porque os construtores dos formulários esperam todos os campos
			form = __()
			form.prefix = self.prefix.resolve(self.request_params)
		elif '_field' in self.request_params:
			defaults = {
				"form": self.admin_view.form,
				"fields": self.get_requested_fields(),
				"formfield_callback": self.admin_view.formfield_for_dbfield,
			}
			form = modelform_factory(self.model, **defaults)
			form.prefix = self.prefix.resolve(self.request_params)
		else:
			form = __()
			form.prefix = str(self.prefix)
		return form

	def instance_forms(self):
		"""Poda o formulário construído: os campos pedidos que ele tem e os obrigatórios (no cadastro, todos; na alteração, só os de fora do modelo).

		O Django só grava o que está no `cleaned_data` (`construct_instance` e `_save_m2m`): o campo podado
		fica como estava. O obrigatório fora do modelo (as senhas do cadastro de usuário) fica para o envio
		ser validado como na tela normal; o não obrigatório fora do modelo sai, porque desmarcado mudaria o
		registro. No cadastro (#9489), o obrigatório do modelo que o `_field` não nomeia também fica: podado,
		ele não seria validado nem construído e o registro nasceria sem o valor que a tela normal exige.
		"""
		if not self.is_field_post:
			return
		form = self.admin_view.form_obj
		requested = set(self.get_requested_fields())
		model_fields = {field.name for field in self.opts.get_fields()}
		self.allowed_fields = [name for name in form.fields if name in requested]
		keep = set(self.allowed_fields)
		# cadastro = sem objeto de origem (edit.py: `org_obj is None`); na alteração o objeto já tem o valor do
		# obrigatório do modelo, então podá-lo não deixa o registro incompleto
		is_add = self.admin_view.org_obj is None
		keep.update(name for name, field in form.fields.items()
					if field.required and (is_add or name not in model_fields))
		for name in list(form.fields):
			if name not in keep:
				del form.fields[name]

	def valid_forms(self, __):
		if self.is_field_post and not self.allowed_fields:
			# nenhum campo pedido é da tela: recusa sem chamar a cadeia, para os plugins de dentro (ex.: o
			# Workflow do produto, que lê o cleaned_data do estado) não rodarem sobre o formulário vazio
			form = self.admin_view.form_obj
			form.is_valid()
			form.add_error(None, _('None of the requested fields can be changed on this screen.'))
			return False
		return __()

	def get_form_layout(self, __):
		if self.is_field_post:
			return Layout(*self.admin_view.form_obj.fields)
		if '_field' in self.request_params:
			return Layout(*self.get_requested_fields())
		return __()

	def get_context(self, context):
		context['form_url'] = self.request.path
		return context

	def get_form_datas(self, datas):
		if self.admin_view.request_method == 'get' and '_field' in self.request_params:
			initial = datas.setdefault('initial', {})
			fields = self.request_params["_field"].split(',')
			initial_new = {}
			for key in fields:
				key_prefix = key
				if self.admin_view.model_form.prefix:
					key = re.sub('^' + re.escape(self.admin_view.model_form.prefix + '-'), '', key)
				try:
					field = self.opts.get_field(key)
				except FieldDoesNotExist:
					continue
				if isinstance(field, models.ManyToManyField):
					initial_new[key] = self.request_params[key_prefix].split(",")
				else:
					# field value without a prefix
					initial_new[key] = self.request_params[key_prefix]
			initial.update(initial_new)
		return datas


class QuickFormFormSetPlugin(BaseAdminPlugin):
	inlineformset_prefix = 'quickformset'

	def init_request(self, *args, **kwargs):
		return bool(isinstance(self.admin_view, ModelFormAdminView) and
		            self.request.GET.get(QUICKFORM_0_VAR) is None and
		            is_ajax(self.request) or
		            self.request.GET.get('_ajax'))

	def get_formset(self, formset, **kwargs):
		self.fk_prefix = formset.get_default_prefix()
		return formset

	def get_model_form(self, form, **kwargs):
		prefix = QuickFormPrefix(f'quickform-{self.opts.app_label}-{self.opts.model_name}')
		if self.request.method == "POST":
			form.prefix = prefix.resolve(self.request.POST)
		return form

	def get_formset_attrs(self, attrs):
		"""Changes the default prefix to not conflict with the default form

		O envio só é lido no formato ``quickformset-<campo>-<hash>``. Um inline enviado sob o prefixo
		padrão da tela (``parts-``) não é lido: ``QuickFormPrefix.resolve`` cai no ramo genérico e devolve
		o mesmo prefixo (``parts-0``) a todos os inlines, o conjunto reprova com o controle ausente e a
		resposta ajax é ``error`` (``AjaxFormPlugin.get_response``), e não ``success`` (#9544).
		"""
		prefix = QuickFormPrefix(self.inlineformset_prefix + "-" + self.fk_prefix)
		if self.request.method == "GET":
			attrs['prefix'] = str(prefix)
		else:
			data = attrs.get('data', self.request.POST)
			attrs['prefix'] = prefix.resolve(data)
		return attrs


class RelatedFieldWidgetWrapper(forms.Widget):
	"""
	This class is a wrapper to a given widget to add the add icon for the
	admin interface.
	"""
	quickform_btn_template = "xadmin/plugins/quickform_btn.html"

	def __init__(self, widget, rel, add_url, rel_add_url, change_url=None, rel_change_url=None, **kwargs):
		self.needs_multipart_form = widget.needs_multipart_form
		self.attrs = widget.attrs
		self.choices = widget.choices
		self.is_required = widget.is_required
		self.widget = widget
		self.rel = rel

		self.add_url = add_url
		self.rel_add_url = rel_add_url
		self.change_url = change_url
		self.rel_change_url = rel_change_url

		if hasattr(self, 'input_type'):
			self.input_type = widget.input_type

		self.kwargs = kwargs
		self.request_params = kwargs.pop('request_params', {})

	def __deepcopy__(self, memo):
		obj = copy.copy(self)
		obj.widget = copy.deepcopy(self.widget, memo)
		obj.attrs = self.widget.attrs
		memo[id(self)] = obj
		return obj

	@property
	def media(self):
		media = self.widget.media + vendor('xadmin.plugin.quick-form.js')
		return media

	def resolve_field_name_if_inline(self, name):
		"""When the original field is an inline the name should be changed to the original."""
		new_name = self.request_params.get('_field_inline_' + name)
		return (new_name and new_name[0]) or name

	def render_extra_output(self, name, value, **kwargs):
		"""render inside container"""
		return None

	def render(self, name, value, attrs=None, **kwargs):
		name = self.resolve_field_name_if_inline(name)
		self.widget.choices = self.choices
		output = []
		output.extend(['<div class="d-flex align-items-start input-group quick-form-field">'])
		# o nome (vindo do formulário ou do parâmetro de URL `_field_inline_`) é o único texto solto
		# escrito num atributo: passa por format_html para sair escapado (#9490)
		output.extend([format_html('<div class="flex-grow-1 mr-2" id="id_{}_wrap_container">', name),
		               self.widget.render(name, value, attrs=attrs, **kwargs), '</div>'])
		if self.change_url:
			refresh_url = self.rel_change_url
			if refresh_url:
				refresh_url += "?" + urllib.parse.urlencode({'_field': name, name: ''})
			title_i18n_change = self.kwargs.get('title_i18n_change', _('Change %s'))
			html = render_to_string(self.quickform_btn_template, context={
				'title': title_i18n_change % self.rel.model._meta.verbose_name,
				'css_class': 'btn btn-primary',
				'editable_url': self.change_url,
				'refresh_url': refresh_url,
				'for_id': name,
				'icon': 'fa fa-edit',
				'action': 'change'
			})
			output.append(html)
		if self.add_url:
			refresh_url = self.rel_add_url
			if refresh_url:
				refresh_url += "?" + urllib.parse.urlencode({'_field': name, name: ''})
			title_i18n_add = self.kwargs.get('title_i18n_add', _('Create New %s'))
			html = render_to_string(self.quickform_btn_template, context={
				'title': title_i18n_add % self.rel.model._meta.verbose_name,
				'css_class': 'btn btn-primary',
				'editable_url': self.add_url,
				'refresh_url': refresh_url,
				'for_id': name,
				'icon': 'fa fa-plus',
				'action': 'add'
			})
			output.append(html)
		if extra_output := self.render_extra_output(name, value, attrs=attrs, **kwargs):
			output.extend(extra_output)
		output.extend(['</div>'])
		# a junção em mark_safe é segura porque cada pedaço já vem seguro: os literais do código, o abridor
		# do bloco (format_html, com o nome escapado), o widget de dentro (que escapa o que escreve), os
		# botões (render_to_string, com escape automático) e o que render_extra_output devolve, que a
		# extensão entrega já marcado como seguro
		return mark_safe(''.join(output))

	def build_attrs(self, extra_attrs=None, **kwargs):
		"""Helper function for building an attribute dictionary."""
		self.attrs = self.widget.build_attrs(extra_attrs=None, **kwargs)
		return self.attrs

	def value_from_datadict(self, data, files, name):
		return self.widget.value_from_datadict(data, files, name)

	def id_for_label(self, id_):
		return self.widget.id_for_label(id_)


class QuickAddBtnPlugin(BaseAdminPlugin):
	# Allows you to delete fields changed by the plugin
	quick_addbtn_fields_exclude = ()
	# Allows exclude db field like (modes.CharField)
	quick_addbtn_db_fields_exclude = ()
	# Fields that can be edited after being added.
	quick_changebtn_db_fields = ()
	# Always enable
	quick_addbtn_enabled = True

	def init_request(self, *args, **kwargs):
		return self.quick_addbtn_enabled

	def add_screen_accepts_user(self, model):
		"""Diz se a tela de adicionar do `model` aceita o usuário (#9487), a mesma decisão que a própria tela toma.

		A tela recusa por falta da permissão ou porque o admin não permite adicionar (`remove_permissions`,
		`has_add_permission` sobrescrito): `CreateAdminView.init_request` chama `has_add_permission()`
		(edit.py:426-427; base.py:746-747). A classe mesclada é instanciada SEM `setup`: o `setup` roda
		`init_request` (que levanta PermissionDenied a quem a tela recusa) e o `prepare_form`, que volta a chamar
		este plugin por campo. `user` e `request` vão na INSTÂNCIA (o `__init__` já define `opts`, base.py:637), nunca na classe, porque a classe
		mesclada é compartilhada pelo cache do site (sites.py:522-537). Resultado guardado por modelo na instância
		do plugin: uma conferência por modelo, não por campo.

		Limite: sem `setup`, os plugins da view de adicionar não rodam; só vale a decisão do admin. O
		`LityPlugin` do plus_base troca `has_add_permission` da view no `setup` (xplugins/lity.py:95-97), o que
		aqui não é visto (a URL do diálogo do "+" não leva `lity=1`, então nenhum caso conhecido quebra).
		"""
		cache = self.__dict__.setdefault('_add_screen_accepts', {})
		if model not in cache:
			view = self.admin_site.get_view_class(CreateAdminView, self.admin_site.get_registry(model))()
			view.user, view.request = self.user, self.request
			cache[model] = bool(view.has_add_permission())
		return cache[model]

	def get_refresh_add_url(self):
		"""Endereço que o "+" usa para atualizar o campo depois de salvar um item novo (#9487).

		A tela de adicionar do modelo da tela, como sempre; mas ela responde 403 a quem recusa, e o campo ficaria sem o
		item novo, sem aviso. Nesse caso, no formulário principal de um objeto do modelo da tela que o usuário pode
		alterar, usa-se a tela de alterar dele, que devolve o mesmo campo (o botão de alterar já a usa). A linha de
		inline fica de fora (tem `parent_model` e o objeto da tela é o do pai: o endereço de alterar pediria o registro
		errado); ali, e sem objeto, o endereço segue o de adicionar.
		"""
		instance = getattr(self.admin_view, "org_obj", None)
		if (not hasattr(self.admin_view, 'parent_model') and isinstance(instance, self.model) and
				self.has_model_perm(self.model, 'change') and not self.add_screen_accepts_user(self.model)):
			return self.get_model_url(self.model, 'change', instance.pk)
		return self.get_model_url(self.model, 'add')

	def formfield_for_dbfield(self, formfield, db_field, **kwargs):
		if db_field.name in self.quick_addbtn_fields_exclude or \
				isinstance(db_field, self.quick_addbtn_db_fields_exclude):
			return formfield  # disabled to this types
		elif formfield and self.model in self.admin_site._registry and \
				isinstance(db_field, (models.ForeignKey, models.ManyToManyField)) and \
				hasattr(formfield.widget, "choices"):
			rel_model = get_model_from_relation(db_field)
			if rel_model in self.admin_site._registry:
				add_url = rel_add_url = change_url = rel_change_url = None
				# o "+" abre a tela de adicionar do modelo relacionado num diálogo: só é desenhado se ela aceita o usuário
				# (a permissão dele primeiro, que é barata)
				if self.has_model_perm(rel_model, 'add') and self.add_screen_accepts_user(rel_model):
					add_url = self.get_model_url(rel_model, 'add')
					rel_add_url = self.get_refresh_add_url()
				# Configure the editing of foreign key data
				if (self.has_model_perm(rel_model, 'change') and
						isinstance(db_field, models.ForeignKey) and
						db_field.name in self.quick_changebtn_db_fields):
					instance = getattr(self.admin_view, "org_obj", None)
					rel_instance = instance and getattr(instance, db_field.name)
					if instance and rel_instance:
						change_url = self.get_model_url(rel_model, 'change', rel_instance.pk)
						rel_change_url = self.get_model_url(self.model, 'change', instance.pk)
				if add_url or change_url:
					formfield.widget = RelatedFieldWidgetWrapper(
						formfield.widget,
						db_field.remote_field,
						add_url, rel_add_url,
						change_url, rel_change_url,
						request_params=self.request.GET.copy())
		return formfield


site.register_plugin(QuickFormPlugin, ModelFormAdminView)
site.register_plugin(QuickFormFormSetPlugin, ModelFormAdminView)
site.register_plugin(QuickAddBtnPlugin, ModelFormAdminView)

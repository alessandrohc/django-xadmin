# coding=utf-8
"""Registered through xadmin's normal autodiscover, exactly as a real app would be.

``reversion_enable = True`` is the flag ``xversion.register_models()`` looks for, and
``inlines`` is a plain list rather than a property on purpose -- register_models()
deliberately skips admins whose ``inlines`` is a property, so a property here would make
the positive test pass for the wrong reason.
"""
from django import forms
from django.http import HttpResponse

from xadmin.plugins.actions import BaseActionView
from xadmin.sites import site
from xadmin.views import BaseAdminPlugin  # noqa: F401  (keeps import order honest)

from test_xadmin.fixtureapp.models import (Author, Book, Crate, Gadget, Label, Note, Part, Ranked, RankedUuid, Slot, Tag,
                                          Vault)
from test_xadmin.fixtureapp.resources import BookResource


class BookInline:
    model = Book
    extra = 1
    style = 'tab'


class AuthorAdmin:
    list_display = ('name',)
    reversion_enable = True
    inlines = [BookInline]


class BookAdmin:
    list_display = ('title',)
    # #7396: both import/export menu plugins only wake up when they find a resource
    # class here. Book carries that role so the changelist exercises
    # ExportMenuPlugin.block_top_toolbar (where the ExportForm call lives) and the
    # import button, neither of which had any coverage. Author deliberately stays
    # without import_export_args: it keeps the modelresource_factory() fallback covered.
    import_export_args = {
        'import_resource_class': BookResource,
        'export_resource_class': BookResource,
    }


class MarkSeenAction(BaseActionView):
    """Probe action (#8930): renames the selected rows and answers nothing, so the list redirects."""
    action_name = 'mark_seen'
    description = 'Mark the selected rows as seen'
    model_perm = 'change'

    def do_action(self, queryset):
        queryset.update(name='seen')


class ReplyAction(BaseActionView):
    """Probe action (#8930): answers with a response of its own, which the POST must return as it is."""
    action_name = 'reply'
    description = 'Answer with the number of selected rows'
    model_perm = 'change'

    def do_action(self, queryset):
        return HttpResponse('replied %d' % queryset.count())


class RankedAdmin:
    list_display = ('name', 'position')
    # turns the sortable list on: the ``save-order`` route reads it (#8930)
    list_order_field = 'position'
    # ``?_q_=<text>`` narrows the list: a selected id the list leaves out must not be acted on (#8930)
    search_fields = ('name',)
    actions = [MarkSeenAction, ReplyAction]

    @property
    def formats(self):
        # só os binários, como os admins do plus_base que restringem a lista (User, Section e Info do plus_base e o do
        # plus_log_http): o índice do `format` da exportação vale contra esta lista, não contra a padrão (#8985). O xadmin
        # copia o atributo que não é chamável para o plugin (`_get_merge_attrs`, sites.py:436-442), então o `self` aqui é o
        # plugin e a property não lê nada dele
        from import_export.formats import base_formats
        return (base_formats.XLS, base_formats.XLSX)


class TagAdmin:
    list_display = ('name',)
    actions = [MarkSeenAction]


class RankedUuidAdmin:
    list_display = ('name', 'position')
    # the sortable list on a UUID key: the ``save-order`` route converts the ids with the key field (#8986)
    list_order_field = 'position'


class NoteAdmin:
    list_display = ('name',)
    # each user only sees the notes they own: the ``ModelPermissionPlugin`` narrows ``queryset()`` (plugins/auth.py:154-163).
    # The owner is left out of ``list_display`` on purpose: the plugin removes it for a non-superuser (auth.py:165-170)
    user_can_access_owned_objects_only = True
    user_owned_objects_field = 'owner'


site.register(Author, AuthorAdmin)
site.register(Book, BookAdmin)
site.register(Ranked, RankedAdmin)
site.register(Tag, TagAdmin)
site.register(RankedUuid, RankedUuidAdmin)
site.register(Note, NoteAdmin)


class GadgetForm(forms.ModelForm):
    """Classe de formulário da tela normal do ``Gadget`` (#9455), no formato do cadastro de usuário do produto.

    ``confirm`` faz o papel das senhas do ``PubUserCreationForm``: obrigatório e fora do modelo, só no
    cadastro. ``clean_name`` é o ajuste que a tela normal aplica e o formulário rápido tem de repetir.
    ``keep_notes`` faz o papel das caixas de perfil do produto: opcional, fora do modelo, e desmarcada no
    envio apaga as notas (como a caixa desmarcada tira o perfil); fora do ``cleaned_data``, nada muda.
    """
    confirm = forms.CharField(required=True)
    keep_notes = forms.BooleanField(required=False)

    class Meta:
        model = Gadget
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # a tela de alterar não pede a confirmação, como a de usuário não pede as senhas
            self.fields.pop('confirm', None)

    def clean_name(self):
        return self.cleaned_data['name'].upper()

    def save(self, commit=True):
        if 'keep_notes' in self.cleaned_data and not self.cleaned_data['keep_notes']:
            self.instance.notes = ''
        return super().save(commit)


class PartInline:
    # inline do ``Gadget`` (#9245): só aparece a quem tem alguma permissão no ``Part`` (``inline.py:510-514``)
    model = Part
    extra = 1
    style = 'tab'


class LabelInline:
    model = Label
    extra = 1
    style = 'tab'


class GadgetAdmin:
    list_display = ('name',)
    form = GadgetForm
    readonly_fields = ('locked',)
    inlines = [PartInline, LabelInline]

    def get_form_exclude(self):
        # ``tags`` só existe na tela de alterar: o caso do ``groups`` do usuário no produto (#9455, M19)
        exclude = ['hidden']
        if self.org_obj is None:
            exclude.append('tags')
        return exclude


site.register(Gadget, GadgetAdmin)


class VaultAdmin:
    list_display = ('name',)
    # o admin que não permite adicionar a ninguém (#9487), como o de comentários e os do `plus_elfinder`: a tela de
    # adicionar dele responde 403 até ao superusuário (`edit.py:426-427`, `base.py:746-747`)
    remove_permissions = ['add']


class SlotInline:
    # inline de outro modelo, com um campo de relação que recusa (`vault`) e outro que aceita (`tag`) (#9487)
    model = Slot
    extra = 1
    style = 'tab'


class CrateChildInline:
    # o inline do mesmo modelo do pai: o objeto da tela (o pai) é um `Crate`, como o da linha (#9487)
    model = Crate
    fk_name = 'parent'
    extra = 1
    style = 'tab'


class CrateAdmin:
    list_display = ('name',)
    inlines = [SlotInline, CrateChildInline]
    # o botão de alterar do campo `tag` (#9487): o endereço de atualização dele é o da tela de alterar do `Crate`
    quick_changebtn_db_fields = ('tag',)


class SlotAdmin:
    list_display = ('crate',)


site.register(Vault, VaultAdmin)
site.register(Crate, CrateAdmin)
site.register(Slot, SlotAdmin)

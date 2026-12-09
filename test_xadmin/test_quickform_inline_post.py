# coding=utf-8
"""O formulário rápido (``_ajax`` + ``_field``) numa tela com inlines (#9245).

O ``InlineFormsetPlugin`` liga ao POST todo inline que o ator vê, inclusive o só para leitura, e o envio do
``_field`` não traz o ManagementForm deles: ``valid_forms`` dava falso, a view não gravava nada e o
``AjaxFormPlugin`` ainda respondia ``success``. A correção (DEC-5) tira de ``self.formsets``, no ``_field``
de alterar, o inline cujos dados não vieram — decidido pelo POST cru: qualquer chave sob o prefixo
resolvido (``quickformset-<fk>-<hash>``) ou sob o prefixo padrão da tela normal (``parts-``).

O admin de prova é o ``GadgetAdmin`` do ``fixtureapp`` com os inlines ``PartInline`` e ``LabelInline``. Os
atores daqui são próprios: o ator de ``test_quickform_field_post.py`` (#9455) não tem permissão nos modelos
dos inlines, e por isso não vê inline (``inline.py:510-514``).

Comando (no ``docker-project/``):
    docker compose exec -T django bash -lc 'cd /opt/project/packages/django-xadmin && \
        /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_quickform_inline_post'

O cliente é montado com ``raise_request_exception=False``: um 500 aparece como status, não como exceção.
"""
import json

from django.contrib.auth.models import Permission, User
from django.test import Client, TestCase

from test_xadmin.fixtureapp.models import Gadget, Label, Part

ADD_URL = '/xadmin/xadmin_fixture/gadget/add/'
QF_PARTS = 'quickformset-parts-ab12c'
QF_LABELS = 'quickformset-labels-ab12c'


def change_url(pk):
    return f'/xadmin/xadmin_fixture/gadget/{pk}/update/'


def inline_data(prefix, rows, initial=0):
    """O ManagementForm e as linhas de um inline, como o navegador os envia (``rows``: dicts campo → valor)."""
    data = {f'{prefix}-TOTAL_FORMS': str(len(rows)), f'{prefix}-INITIAL_FORMS': str(initial),
            f'{prefix}-MIN_NUM_FORMS': '0', f'{prefix}-MAX_NUM_FORMS': '1000'}
    for index, row in enumerate(rows):
        for key, value in row.items():
            data[f'{prefix}-{index}-{key}'] = value
    return data


class QuickFormInlineBase(TestCase):
    """Atores com cada permissão nos modelos dos inlines e um ``Gadget`` com dois ``Part`` e um ``Label``."""

    GADGET = ('change_gadget', 'view_gadget')

    @classmethod
    def _actor(cls, name, *codenames):
        user = User.objects.create_user(name, f'{name}@example.com', 'not-a-real-password', is_staff=True)
        user.user_permissions.set(Permission.objects.filter(
            content_type__app_label='xadmin_fixture', codename__in=codenames))
        return user

    @classmethod
    def setUpTestData(cls):
        # edita os dois inlines: alterar, adicionar e excluir
        cls.editor = cls._actor('qi-editor', *cls.GADGET, 'change_part', 'add_part', 'delete_part',
                                'change_label', 'add_label', 'delete_label')
        # inline só para leitura (o ``InlineFormsetPlugin`` o liga ao POST do mesmo jeito)
        cls.reader = cls._actor('qi-reader', *cls.GADGET, 'view_part', 'view_label')
        # alterar sem excluir; adicionar sem alterar; excluir sem alterar
        cls.changer = cls._actor('qi-changer', *cls.GADGET, 'change_part', 'change_label')
        cls.adder = cls._actor('qi-adder', *cls.GADGET, 'add_part', 'add_label')
        cls.deleter = cls._actor('qi-deleter', *cls.GADGET, 'delete_part', 'delete_label')
        cls.add_actor = cls._actor('qi-add-actor', 'add_gadget', 'view_gadget', 'add_part', 'add_label')

    def setUp(self):
        self.client = Client(raise_request_exception=False)
        self.gadget = Gadget.objects.create(name='ORIGINAL', code='c-orig', notes='n-orig')
        self.part1 = Part.objects.create(gadget=self.gadget, label='p1')
        self.part2 = Part.objects.create(gadget=self.gadget, label='p2')
        self.label1 = Label.objects.create(gadget=self.gadget, text='l1')

    def _login(self, actor):
        self.client.force_login(actor)

    def _inline_state(self):
        return {'parts': sorted(Part.objects.filter(gadget=self.gadget).values_list('pk', 'label')),
                'labels': sorted(Label.objects.filter(gadget=self.gadget).values_list('pk', 'text'))}

    def _gadget_name(self):
        return Gadget.objects.get(pk=self.gadget.pk).name

    def _assert_screen_has_inlines(self, actor):
        """Pré-condição de todo caso: a tela de alterar do ator tem os dois inlines (senão o caso passa vazio)."""
        self._login(actor)
        response = self.client.get(change_url(self.gadget.pk))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for prefix in ('parts', 'labels'):
            self.assertIn(f'{prefix}-TOTAL_FORMS', body,
                          msg=f'the change screen of {actor.username} must show the {prefix} inline')

    def _quick_change(self, fields, data):
        return self.client.post(change_url(self.gadget.pk) + f'?_ajax=1&_field={fields}', data)

    def _json(self, response):
        self.assertEqual(response.status_code, 200, msg='the quick form must answer, not %s' % response.status_code)
        return json.loads(response.content)

    def _both_inlines_data(self, part_label='p1-edited', label_text='l1-edited'):
        data = {}
        data.update(inline_data(QF_PARTS, [
            {'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': part_label},
            {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'}], initial=2))
        data.update(inline_data(QF_LABELS, [
            {'id': self.label1.pk, 'gadget': self.gadget.pk, 'text': label_text}], initial=1))
        return data


class QuickFormChangeWithoutInlineDataTests(QuickFormInlineBase):
    """O ``_field`` de alterar que não traz dado de inline grava o que nomeia e deixa os inlines como estão."""

    def test_quickform_post_change_saves_named_field_on_screen_with_inlines(self):
        """AC-9245-23: sem dados de inline, o campo nomeado é gravado, com inline de alterar e com inline só para leitura."""
        for actor in (self.editor, self.reader):
            with self.subTest(actor=actor.username):
                Gadget.objects.filter(pk=self.gadget.pk).update(name='ORIGINAL')
                self._assert_screen_has_inlines(actor)
                payload = self._json(self._quick_change('name', {'name': f'by {actor.username}'}))
                self.assertEqual(payload.get('result'), 'success', msg=str(payload))
                self.assertEqual(self._gadget_name(), f'BY {actor.username.upper()}',
                                 msg='the quick form answered success but did not save the named field')

    def test_quickform_post_change_keeps_inline_records_when_their_data_did_not_come(self):
        """AC-9245-24: o que o envio não trouxe de inline não é criado, alterado nem apagado, nem no inline de alterar."""
        before = self._inline_state()
        for actor in (self.editor, self.reader):
            with self.subTest(actor=actor.username):
                self._assert_screen_has_inlines(actor)
                payload = self._json(self._quick_change('name', {'name': f'keep {actor.username}'}))
                self.assertEqual(payload.get('result'), 'success', msg=str(payload))
                # pré-condição positiva: o campo nomeado foi gravado no mesmo envio
                self.assertEqual(self._gadget_name(), f'KEEP {actor.username.upper()}',
                                 msg='precondition: the named field must be saved in the same request')
                self.assertEqual(self._inline_state(), before, msg='an inline record changed')

    def test_quickform_post_change_does_not_save_fields_the_normal_form_hides_on_screen_with_inlines(self):
        """AC-9245-23: o campo excluído e o somente leitura nomeados não são gravados numa tela com inline."""
        for actor in (self.editor, self.reader):
            with self.subTest(actor=actor.username):
                self._assert_screen_has_inlines(actor)
                payload = self._json(self._quick_change('name,hidden,locked', {
                    'name': 'renamed', 'hidden': 'leak', 'locked': 'leak'}))
                self.assertEqual(payload.get('result'), 'success', msg=str(payload))
                gadget = Gadget.objects.get(pk=self.gadget.pk)
                self.assertEqual(gadget.name, 'RENAMED', msg='precondition: the allowed field must be saved')
                self.assertEqual((gadget.hidden, gadget.locked), ('kept', 'kept'),
                                 msg='a field the normal form does not offer was saved')

    def test_quickform_post_change_keeps_unnamed_fields_on_screen_with_inlines(self):
        """AC-9245-23: o que o ``_field`` não nomeia (campo da tela, opcional fora do modelo) fica como estava."""
        for actor in (self.editor, self.reader):
            with self.subTest(actor=actor.username):
                Gadget.objects.filter(pk=self.gadget.pk).update(notes='n-orig')
                self._assert_screen_has_inlines(actor)
                payload = self._json(self._quick_change('name', {'name': 'only name'}))
                self.assertEqual(payload.get('result'), 'success', msg=str(payload))
                gadget = Gadget.objects.get(pk=self.gadget.pk)
                self.assertEqual(gadget.name, 'ONLY NAME', msg='precondition: the named field must be saved')
                self.assertEqual((gadget.code, gadget.notes), ('c-orig', 'n-orig'),
                                 msg='a field the `_field` does not name changed')

    def test_quickform_post_change_without_any_allowed_field_is_refused_on_screen_with_inlines(self):
        """AC-9455-8: `_field` sem campo da tela, numa tela com inline: erro geral, nada gravado, sem 500."""
        before = self._inline_state()
        for actor in (self.editor, self.reader):
            for fields in ('hidden', 'nope'):
                with self.subTest(actor=actor.username, fields=fields):
                    self._assert_screen_has_inlines(actor)
                    response = self._quick_change(fields, {fields: 'x'})
                    self.assertNotEqual(response.status_code, 500, msg='server error')
                    payload = self._json(response)
                    self.assertEqual(payload.get('result'), 'error', msg=str(payload))
                    names = [e.get('name') for e in payload.get('errors') or []]
                    self.assertIn('__all__', names, msg=str(payload))
                    self.assertEqual(self._gadget_name(), 'ORIGINAL')
                    self.assertEqual(self._inline_state(), before)

    def test_quickform_post_change_saves_the_inline_that_came_and_keeps_the_other(self):
        """O caso misto (sem ID): o envio traz os dados de um inline e não os do outro; o enviado grava, o outro fica."""
        self._assert_screen_has_inlines(self.editor)
        data = {'name': 'mixed'}
        data.update(inline_data(QF_PARTS, [
            {'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': 'p1-edited'},
            {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'}], initial=2))
        payload = self._json(self._quick_change('name', data))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(self._gadget_name(), 'MIXED')
        state = self._inline_state()
        self.assertEqual(dict(state['parts'])[self.part1.pk], 'p1-edited', msg='the inline that came was not saved')
        self.assertEqual(state['labels'], [(self.label1.pk, 'l1')], msg='the inline that did not come changed')


class QuickFormChangeWithInlineDataTests(QuickFormInlineBase):
    """O que continua valendo quando o envio traz os dados dos inlines (e a tela normal)."""

    def test_normal_screen_change_saves_the_object_and_its_inlines(self):
        """AC-9245-25: a tela normal de alterar grava o objeto, o ``Part`` editado, o novo e o ``Label``."""
        self._login(self.editor)
        data = {'name': 'screen', 'code': 'c-orig', 'notes': 'n-orig', 'keep_notes': 'on'}
        data.update(inline_data('parts', [
            {'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': 'p1-edited'},
            {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'},
            {'id': '', 'gadget': self.gadget.pk, 'label': 'p3-new'}], initial=2))
        data.update(inline_data('labels', [
            {'id': self.label1.pk, 'gadget': self.gadget.pk, 'text': 'l1-edited'}], initial=1))
        response = self.client.post(change_url(self.gadget.pk), data)
        self.assertEqual(response.status_code, 302, msg='the normal screen must save and redirect')
        self.assertEqual(self._gadget_name(), 'SCREEN')
        state = self._inline_state()
        self.assertEqual(sorted(label for __, label in state['parts']), ['p1-edited', 'p2', 'p3-new'])
        self.assertEqual([text for __, text in state['labels']], ['l1-edited'])

    def test_normal_screen_add_saves_the_object_and_its_inlines(self):
        """AC-9245-25: a tela normal de adicionar grava o objeto e o ``Part`` novo."""
        self._login(self.add_actor)
        data = {'name': 'added', 'code': 'c-new', 'notes': '', 'confirm': 'yes'}
        data.update(inline_data('parts', [{'id': '', 'label': 'p-new'}]))
        data.update(inline_data('labels', []))
        response = self.client.post(ADD_URL, data)
        self.assertEqual(response.status_code, 302, msg='the normal add screen must save and redirect')
        gadget = Gadget.objects.get(name='ADDED')
        self.assertEqual([p.label for p in gadget.parts.all()], ['p-new'])

    def test_quickform_post_change_with_all_inline_data_saves_object_and_inlines(self):
        """AC-9245-25: o `_field` de alterar que traz os dados de todos os inlines grava o objeto e os inlines."""
        self._assert_screen_has_inlines(self.editor)
        data = {'name': 'with inlines'}
        data.update(self._both_inlines_data())
        payload = self._json(self._quick_change('name', data))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(self._gadget_name(), 'WITH INLINES')
        state = self._inline_state()
        self.assertEqual(dict(state['parts'])[self.part1.pk], 'p1-edited', msg='the Part was not saved')
        self.assertEqual([text for __, text in state['labels']], ['l1-edited'], msg='the Label was not saved')

    def test_quickform_post_add_with_all_inline_data_saves_object_and_inlines(self):
        """AC-9245-25: o `_field` de adicionar que traz os dados de todos os inlines grava o objeto e os inlines."""
        self._login(self.add_actor)
        data = {'name': 'quick added', 'confirm': 'yes'}
        data.update(inline_data(QF_PARTS, [{'id': '', 'label': 'p-quick'}]))
        data.update(inline_data(QF_LABELS, [{'id': '', 'text': 'l-quick'}]))
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=name', data))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        gadget = Gadget.objects.get(name='QUICK ADDED')
        self.assertEqual([p.label for p in gadget.parts.all()], ['p-quick'])
        self.assertEqual([item.text for item in gadget.labels.all()], ['l-quick'])

    def test_normal_screen_change_with_invalid_inline_saves_nothing(self):
        """AC-9245-26: a tela normal com um ``Part`` inválido não grava o objeto nem os inlines."""
        self._login(self.editor)
        before = self._inline_state()
        data = {'name': 'screen invalid', 'code': 'c-orig', 'notes': 'n-orig', 'keep_notes': 'on'}
        data.update(inline_data('parts', [
            {'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': ''},
            {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2-edited'}], initial=2))
        data.update(inline_data('labels', [
            {'id': self.label1.pk, 'gadget': self.gadget.pk, 'text': 'l1-edited'}], initial=1))
        response = self.client.post(change_url(self.gadget.pk), data)
        self.assertEqual(response.status_code, 200, msg='the screen must come back with the error')
        self.assertEqual(self._gadget_name(), 'ORIGINAL')
        self.assertEqual(self._inline_state(), before)

    def test_quickform_post_change_with_invalid_inline_saves_nothing(self):
        """AC-9245-26: o `_field` com um ``Part`` inválido (prefixo do formulário rápido) não grava o objeto nem os inlines."""
        self._assert_screen_has_inlines(self.editor)
        before = self._inline_state()
        data = {'name': 'quick invalid'}
        data.update(self._both_inlines_data(part_label=''))
        self._quick_change('name', data)
        self.assertEqual(self._gadget_name(), 'ORIGINAL', msg='the object was saved with an invalid inline')
        self.assertEqual(self._inline_state(), before, msg='an inline was saved with an invalid sibling')

    def test_quickform_post_change_with_invalid_inline_under_default_prefix_saves_nothing(self):
        """AC-9245-26: o inline que veio sob o prefixo padrão da tela (``parts-``), inválido, não é descartado: nada grava."""
        self._assert_screen_has_inlines(self.editor)
        before = self._inline_state()
        data = {'name': 'default prefix'}
        data.update(inline_data('parts', [
            {'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': ''},
            {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'}], initial=2))
        self._quick_change('name', data)
        self.assertEqual(self._gadget_name(), 'ORIGINAL',
                         msg='the invalid inline was dropped and the object saved without it')
        self.assertEqual(self._inline_state(), before)


class QuickFormInlinePermissionTests(QuickFormInlineBase):
    """AC-9245-27: sem a permissão do modelo do inline, o envio não cria, altera nem apaga registro dele."""

    def _screen_post(self, actor, parts_rows, initial=2):
        self._login(actor)
        data = {'name': 'perm', 'code': 'c-orig', 'notes': 'n-orig', 'keep_notes': 'on'}
        data.update(inline_data('parts', parts_rows, initial=initial))
        data.update(inline_data('labels', [], initial=0))
        return self.client.post(change_url(self.gadget.pk), data)

    def _edit_and_add_rows(self):
        return [{'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': 'p1-edited'},
                {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'},
                {'id': '', 'gadget': self.gadget.pk, 'label': 'p3-new'}]

    def test_normal_screen_with_view_only_inline_changes_nothing_in_it(self):
        """AC-9245-27: o ator que só vê o ``Part`` não o cria, não o altera nem o apaga."""
        rows = self._edit_and_add_rows()
        rows[1]['DELETE'] = 'on'
        self._screen_post(self.reader, rows)
        self.assertEqual(self._inline_state()['parts'], [(self.part1.pk, 'p1'), (self.part2.pk, 'p2')])

    def test_normal_screen_with_add_permission_only_creates_but_does_not_edit(self):
        """AC-9245-27: com ``add_part`` e sem ``change_part``, a linha nova é criada e a existente não é alterada."""
        response = self._screen_post(self.adder, self._edit_and_add_rows())
        self.assertEqual(response.status_code, 302, msg='the screen must save what the permission allows')
        labels = sorted(label for __, label in self._inline_state()['parts'])
        self.assertIn('p3-new', labels, msg='control: the permitted add must be saved')
        self.assertNotIn('p1-edited', labels, msg='an existing Part was edited without change_part')

    def test_normal_screen_delete_follows_the_delete_permission(self):
        """AC-9245-27: a linha marcada para excluir só some para quem tem ``delete_part`` (com ``change_part``)."""
        for actor, deleted in ((self.changer, False), (self.editor, True)):
            with self.subTest(actor=actor.username):
                Part.objects.filter(gadget=self.gadget).delete()
                self.part1 = Part.objects.create(gadget=self.gadget, label='p1')
                self.part2 = Part.objects.create(gadget=self.gadget, label='p2')
                rows = [{'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': 'p1', 'DELETE': 'on'},
                        {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'}]
                self._screen_post(actor, rows)
                remaining = [label for __, label in self._inline_state()['parts']]
                self.assertIn('p2', remaining, msg='the untouched Part must stay')
                self.assertEqual('p1' not in remaining, deleted,
                                 msg=f'{actor.username}: wrong outcome for the delete mark')

    def test_normal_screen_with_delete_permission_only_does_not_edit_or_create(self):
        """AC-9245-27: com ``delete_part`` e sem ``change_part`` nem ``add_part``, a linha editada e a nova não são gravadas."""
        self._screen_post(self.deleter, self._edit_and_add_rows())
        self.assertEqual(self._inline_state()['parts'], [(self.part1.pk, 'p1'), (self.part2.pk, 'p2')])

    def test_quickform_post_with_inline_data_changes_nothing_in_a_view_only_inline(self):
        """AC-9245-27: o `_field` que traz dados do ``Part`` ao ator que só o vê não o cria, altera nem apaga."""
        self._assert_screen_has_inlines(self.reader)
        before = self._inline_state()
        data = {'name': 'view only'}
        data.update(inline_data(QF_PARTS, self._edit_and_add_rows(), initial=2))
        self._quick_change('name', data)
        self.assertEqual(self._inline_state()['parts'], before['parts'], msg='a view-only inline was written')


class QuickFormInlineReinforcementTests(QuickFormInlineBase):
    """Reforço pedido pelo review do #9245: os casos de «adicionar» e os controles positivos que faltavam.

    Cada teste daqui prova o mesmo critério dos de cima com a pré-condição positiva (o objeto foi gravado no mesmo
    envio), para o verde não valer por «nada salvou por outro motivo».
    """

    def _invalid_add_data(self, prefix):
        # linha nova inválida: um rótulo acima dos 50 caracteres do campo (a linha em branco seria ignorada como «não mudou»)
        data = {'name': 'bad add', 'code': 'c-new', 'notes': '', 'confirm': 'yes'}
        data.update(inline_data(prefix, [{'id': '', 'label': 'x' * 60}]))
        return data

    def test_normal_screen_add_with_invalid_inline_saves_nothing(self):
        """AC-9245-26: a tela normal de adicionar com um ``Part`` inválido não cria o objeto."""
        self._login(self.add_actor)
        data = self._invalid_add_data('parts')
        data.update(inline_data('labels', []))
        response = self.client.post(ADD_URL, data)
        self.assertEqual(response.status_code, 200, msg='the add screen must come back with the error')
        self.assertFalse(Gadget.objects.filter(name__iexact='bad add').exists(), msg='the object was created')
        self.assertEqual(Part.objects.filter(label__startswith='xxxx').count(), 0)

    def test_quickform_post_add_with_invalid_inline_saves_nothing(self):
        """AC-9245-26: o `_field` de adicionar com um ``Part`` inválido não cria o objeto."""
        self._login(self.add_actor)
        data = self._invalid_add_data(QF_PARTS)
        data.update(inline_data(QF_LABELS, []))
        self.client.post(ADD_URL + '?_ajax=1&_field=name', data)
        self.assertFalse(Gadget.objects.filter(name__iexact='bad add').exists(), msg='the object was created')
        self.assertEqual(Part.objects.filter(label__startswith='xxxx').count(), 0)

    def test_normal_screen_add_without_inline_permission_creates_the_object_only(self):
        """AC-9245-27: sem ``add_part``, o adicionar cria o objeto (controle positivo) e nenhum ``Part``."""
        actor = self._actor('qi-add-no-part', 'add_gadget', 'view_gadget')
        self._login(actor)
        data = {'name': 'no part perm', 'code': 'c-new', 'notes': '', 'confirm': 'yes'}
        data.update(inline_data('parts', [{'id': '', 'label': 'sneaked'}]))
        response = self.client.post(ADD_URL, data)
        self.assertEqual(response.status_code, 302, msg='control: the object itself must be saved')
        gadget = Gadget.objects.get(name='NO PART PERM')
        self.assertEqual(gadget.parts.count(), 0, msg='a Part was created without add_part')

    def test_normal_screen_view_only_inline_with_positive_control(self):
        """AC-9245-27: o ator que só vê o ``Part`` grava o objeto (controle) e não toca no inline."""
        rows = self._edit_rows()
        rows[1]['DELETE'] = 'on'
        response = self._screen_post(self.reader, rows)
        self.assertEqual(response.status_code, 302, msg='control: the screen must save what it may')
        self.assertEqual(self._gadget_name(), 'PERM', msg='control: the object must be saved')
        self.assertEqual(self._inline_state()['parts'], [(self.part1.pk, 'p1'), (self.part2.pk, 'p2')])

    def test_normal_screen_delete_only_inline_with_positive_control(self):
        """AC-9245-27: com só ``delete_part`` o objeto é gravado (controle) e o inline não recebe edição nem linha nova."""
        response = self._screen_post(self.deleter, self._edit_rows())
        self.assertEqual(response.status_code, 302, msg='control: the screen must save what it may')
        self.assertEqual(self._gadget_name(), 'PERM', msg='control: the object must be saved')
        self.assertEqual(self._inline_state()['parts'], [(self.part1.pk, 'p1'), (self.part2.pk, 'p2')])

    def test_quickform_post_view_only_inline_with_positive_control(self):
        """AC-9245-27: o `_field` com dados do ``Part`` para quem só o vê grava o campo nomeado (controle) e não o inline."""
        self._assert_screen_has_inlines(self.reader)
        before = self._inline_state()
        data = {'name': 'view only ctl'}
        data.update(inline_data(QF_PARTS, self._edit_rows(), initial=2))
        payload = self._json(self._quick_change('name', data))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(self._gadget_name(), 'VIEW ONLY CTL', msg='control: the named field must be saved')
        self.assertEqual(self._inline_state()['parts'], before['parts'], msg='a view-only inline was written')

    def test_add_with_view_only_inline_permission_creates_the_object_and_no_part(self):
        """AC-9245-27: quem só vê o ``Part`` (``view_part``) e adiciona o objeto, pela tela e pelo `_field`, não cria linha dele."""
        actor = self._actor('qi-add-view-part', 'add_gadget', 'view_gadget', 'view_part')
        self._login(actor)
        data = {'name': 'view part add', 'code': 'c-new', 'notes': '', 'confirm': 'yes'}
        data.update(inline_data('parts', [{'id': '', 'label': 'sneaked'}]))
        response = self.client.post(ADD_URL, data)
        self.assertEqual(response.status_code, 302, msg='control: the object itself must be saved')
        self.assertEqual(Gadget.objects.get(name='VIEW PART ADD').parts.count(), 0, msg='screen: a Part was created')
        quick = {'name': 'view part quick', 'confirm': 'yes'}
        quick.update(inline_data(QF_PARTS, [{'id': '', 'label': 'sneaked'}]))
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=name', quick))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(Gadget.objects.get(name='VIEW PART QUICK').parts.count(), 0, msg='quick: a Part was created')

    def test_normal_screen_changer_delete_mark_with_positive_control(self):
        """AC-9245-27: quem altera mas não exclui (``change_part``) grava o objeto (controle) e a linha marcada para excluir fica."""
        rows = [{'id': self.part1.pk, 'gadget': self.gadget.pk, 'label': 'p1', 'DELETE': 'on'},
                {'id': self.part2.pk, 'gadget': self.gadget.pk, 'label': 'p2'}]
        response = self._screen_post(self.changer, rows)
        self.assertEqual(response.status_code, 302, msg='control: the screen must save what it may')
        self.assertEqual(self._gadget_name(), 'PERM', msg='control: the object must be saved')
        self.assertEqual(self._inline_state()['parts'], [(self.part1.pk, 'p1'), (self.part2.pk, 'p2')])

    # os mesmos auxiliares da classe de permissões (sem cópia)
    _edit_rows = QuickFormInlinePermissionTests._edit_and_add_rows
    _screen_post = QuickFormInlinePermissionTests._screen_post

# coding=utf-8
"""O envio do formulário rápido com ``_field`` grava só o que a tela normal grava (#9455).

``QuickFormPlugin.get_model_form`` montava, para qualquer envio com ``?_field=``, uma classe nova com
os campos que a URL pedia, sem passar pela cadeia do admin: o campo excluído, o somente leitura e o
que só a tela de alterar tem eram gravados. No produto, quem só podia cadastrar usuários criava um
superusuário. O admin de prova é o ``GadgetAdmin`` do ``fixtureapp`` (exclusão, somente leitura,
classe de formulário com ajuste e com campo obrigatório fora do modelo, M2M só na tela de alterar).

Comando (no ``docker-project/``):
    docker compose exec -T django bash -lc 'cd /opt/project/packages/django-xadmin && \
        /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_quickform_field_post'

O cliente é montado com ``raise_request_exception=False``: um 500 aparece como status, não como
exceção no teste.
"""
import json
import re

from django.contrib.auth.models import Permission, User
from django.test import Client, TestCase

from test_xadmin.fixtureapp.models import Gadget, Tag

ADD_URL = '/xadmin/xadmin_fixture/gadget/add/'
PREFIX_RE = re.compile(r'name="(quickform-xadmin_fixture-gadget-[a-z0-9]+)-name"')
GADGET_PERMS = ('add_gadget', 'change_gadget', 'view_gadget')


def change_url(pk):
    return f'/xadmin/xadmin_fixture/gadget/{pk}/update/'


class QuickFormFieldPostTests(TestCase):
    """Ponta a ponta, pelo gerenciador de plugins e pela view reais, com um ator que não é superusuário."""

    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_user('qf-actor', 'qf-actor@example.com', 'not-a-real-password',
                                             is_staff=True)
        cls.actor.user_permissions.set(Permission.objects.filter(
            content_type__app_label='xadmin_fixture', codename__in=GADGET_PERMS))
        cls.tag_a = Tag.objects.create(name='tag-a')
        cls.tag_b = Tag.objects.create(name='tag-b')

    def setUp(self):
        self.client = Client(raise_request_exception=False)
        self.client.force_login(self.actor)

    def _existing(self):
        gadget = Gadget.objects.create(name='ORIGINAL', code='c-orig', notes='n-orig')
        gadget.tags.set([self.tag_a])
        return gadget

    def _state(self, gadget):
        gadget = Gadget.objects.get(pk=gadget.pk)
        return {'name': gadget.name, 'code': gadget.code, 'notes': gadget.notes, 'hidden': gadget.hidden,
                'locked': gadget.locked, 'tags': sorted(t.name for t in gadget.tags.all())}

    def _json(self, response):
        self.assertEqual(response.status_code, 200, msg='the quick form must answer, not %s' % response.status_code)
        return json.loads(response.content)

    def test_quickform_post_add_saves_only_fields_of_the_normal_form(self):
        """AC-9489-4: no cadastro, só os campos que a tela normal oferece, com o ajuste e o obrigatório dela."""
        for label in ('plain', 'prefixed'):
            with self.subTest(case=label):
                if label == 'plain':
                    query, key = '?_ajax=1&_field=name,code,hidden,locked', lambda f: f
                else:
                    # o prefixo do POST sai das chaves da query (quickform.py:94), não do `_field`
                    p = 'quickform-xadmin_fixture-gadget-ab12c'
                    query = f'?_ajax=1&_field={p}-name,{p}-code,{p}-hidden,{p}-locked&{p}-name='
                    key = lambda f, p=p: f'{p}-{f}'  # noqa: E731
                before = Gadget.objects.count()
                payload = self._json(self.client.post(ADD_URL + query, {
                    key('name'): f'new {label}', key('code'): 'c-new', key('hidden'): 'leak',
                    key('locked'): 'leak', key('confirm'): 'yes'}))
                self.assertEqual(payload.get('result'), 'success', msg=f'{label}: {payload}')
                self.assertEqual(Gadget.objects.count(), before + 1)
                gadget = Gadget.objects.get(pk=payload['obj_id'])
                # o permitido entra, com o ajuste do clean_name da classe da tela
                self.assertEqual(gadget.name, f'NEW {label.upper()}', msg='the form class adjustment must apply')
                self.assertEqual(gadget.code, 'c-new')
                # o excluído e o somente leitura não entram
                self.assertEqual(gadget.hidden, 'kept', msg=f'{label}: an excluded field was saved')
                self.assertEqual(gadget.locked, 'kept', msg=f'{label}: a read-only field was saved')

    def test_quickform_post_add_requires_the_non_model_required_field(self):
        """AC-9489-4 (controle): sem o campo obrigatório fora do modelo, o cadastro é recusado; com ele, gravado."""
        before = Gadget.objects.count()
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=name', {'name': 'no confirm'}))
        self.assertEqual(payload.get('result'), 'error', msg=str(payload))
        self.assertEqual(Gadget.objects.count(), before, msg='a gadget was created without the required field')
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=name',
                                              {'name': 'with confirm', 'confirm': 'yes'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(Gadget.objects.count(), before + 1)

    def test_quickform_post_change_saves_only_fields_of_the_normal_form(self):
        """AC-9489-4: na alteração, o excluído e o somente leitura nomeados no `_field` não são gravados."""
        gadget = self._existing()
        payload = self._json(self.client.post(change_url(gadget.pk) + '?_ajax=1&_field=name,hidden,locked',
                                              {'name': 'renamed', 'hidden': 'leak', 'locked': 'leak'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        state = self._state(gadget)
        self.assertEqual(state['name'], 'RENAMED', msg='the allowed field must be saved with the adjustment')
        self.assertEqual(state['hidden'], 'kept', msg='an excluded field was saved')
        self.assertEqual(state['locked'], 'kept', msg='a read-only field was saved')

    def test_quickform_post_change_keeps_unnamed_fields(self):
        """AC-9455-7: os campos da tela normal que o `_field` não nomeia ficam como estavam, inclusive o M2M."""
        gadget = self._existing()
        payload = self._json(self.client.post(change_url(gadget.pk) + '?_ajax=1&_field=name', {'name': 'only name'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        state = self._state(gadget)
        self.assertEqual(state['name'], 'ONLY NAME')
        self.assertEqual((state['code'], state['notes'], state['tags']), ('c-orig', 'n-orig', ['tag-a']),
                         msg='an unnamed field of the normal form changed')

    def test_quickform_post_change_keeps_object_when_optional_form_field_is_unnamed(self):
        """AC-9455-7: o campo opcional fora do modelo que o `_field` não nomeia não age sobre o objeto."""
        gadget = self._existing()
        # controle positivo: nomeado e desmarcado, o campo apaga as notas, como a tela normal faria
        payload = self._json(self.client.post(change_url(gadget.pk) + '?_ajax=1&_field=name,keep_notes',
                                              {'name': 'named'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(self._state(gadget)['notes'], '', msg='precondition: the unchecked box clears the notes')
        gadget = self._existing()
        payload = self._json(self.client.post(change_url(gadget.pk) + '?_ajax=1&_field=name', {'name': 'unnamed'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        state = self._state(gadget)
        self.assertEqual(state['name'], 'UNNAMED')
        self.assertEqual(state['notes'], 'n-orig', msg='an optional form field the `_field` does not name changed the object')

    def test_quickform_post_without_any_allowed_field_is_refused(self):
        """AC-9455-8: `_field` sem campo da tela normal → recusa com erro geral, nada gravado, sem 500."""
        gadget = self._existing()
        cases = {
            'add, excluded field': (ADD_URL + '?_ajax=1&_field=hidden', {'hidden': 'leak', 'confirm': 'yes'}),
            'add, unknown field': (ADD_URL + '?_ajax=1&_field=nope', {'nope': 'x', 'confirm': 'yes'}),
            'change, excluded field': (change_url(gadget.pk) + '?_ajax=1&_field=hidden', {'hidden': 'leak'}),
            'change, unknown field': (change_url(gadget.pk) + '?_ajax=1&_field=nope', {'nope': 'x'}),
        }
        before_state = self._state(gadget)
        for label, (url, data) in cases.items():
            with self.subTest(case=label):
                before = Gadget.objects.count()
                response = self.client.post(url, data)
                self.assertNotEqual(response.status_code, 500, msg=f'{label}: server error')
                payload = self._json(response)
                self.assertEqual(payload.get('result'), 'error', msg=f'{label}: {payload}')
                names = [e.get('name') for e in payload.get('errors') or []]
                self.assertIn('__all__', names, msg=f'{label}: the refusal must be a non-field error: {payload}')
                self.assertEqual(Gadget.objects.count(), before, msg=f'{label}: a row was created')
                self.assertEqual(self._state(gadget), before_state, msg=f'{label}: the object changed')

    def test_quickform_get_refresh_on_add_returns_change_only_m2m(self):
        """AC-9455-3: o GET ajax de refresh à tela de adicionar devolve o M2M que só a de alterar tem, selecionado."""
        ids = [str(self.tag_a.pk), str(self.tag_b.pk)]
        response = self.client.get(ADD_URL, {'_field': 'tags', 'tags': ','.join(ids)},
                                   HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('name="tags"', body, msg='the refreshed field is missing')
        self.assertNotIn('name="name"', body, msg='the refresh must return only the named field')
        for pk in ids:
            self.assertRegex(body, r'value="%s"[^>]*selected' % re.escape(pk),
                             msg=f'the id {pk} must come selected')

    def test_quickform_plus_dialog_creates_the_item(self):
        """AC-9455-4: o "+" (GET sem `_field`, envio ao `request.path` com o prefixo devolvido) cria o item."""
        page = self.client.get(ADD_URL, {'_ajax': '1'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(page.status_code, 200)
        match = PREFIX_RE.search(page.content.decode())
        self.assertIsNotNone(match, msg='the quick form must render prefixed inputs')
        prefix = match.group(1)
        before = Gadget.objects.count()
        payload = self._json(self.client.post(ADD_URL, {f'{prefix}-name': 'from dialog', f'{prefix}-code': 'c-d',
                                                        f'{prefix}-confirm': 'yes'},
                                              HTTP_X_REQUESTED_WITH='XMLHttpRequest'))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(Gadget.objects.count(), before + 1)
        gadget = Gadget.objects.get(pk=payload['obj_id'])
        self.assertEqual((gadget.name, gadget.code), ('FROM DIALOG', 'c-d'))

    # --- #9489: o cadastro com `_field` mantém os campos obrigatórios do modelo que a lista omite ---

    def _assert_refused_on_name(self, response, label):
        """Recusa como a tela normal: 200 (não 500), `error` e o aviso de obrigatório no campo `name`.

        O nome do erro termina em `name` porque o "+" devolve o campo com o prefixo do formulário rápido.
        """
        self.assertNotEqual(response.status_code, 500, msg=f'{label}: server error')
        payload = self._json(response)
        self.assertEqual(payload.get('result'), 'error', msg=f'{label}: {payload}')
        entries = [e for e in payload.get('errors') or [] if (e.get('name') or '').endswith('name')]
        self.assertTrue(entries, msg=f'{label}: the required field must be refused in place: {payload}')
        # a mensagem é a mesma da tela normal para o mesmo corpo (medido em runs/diag-4.log, itens j e l)
        self.assertIn('This field is required.', entries[0].get('errors') or [],
                      msg=f'{label}: the refusal must be the required-field warning: {payload}')
        return payload

    def test_quickform_post_add_refuses_missing_model_required_field(self):
        """AC-9489-1: o cadastro com `_field` sem o valor do obrigatório do modelo é recusado, sem criar nada (3 casos)."""
        existing = self._existing()
        cases = {
            # o `_field` nomeia só o obrigatório de fora do modelo
            'confirm only': (ADD_URL + '?_ajax=1&_field=confirm', {'confirm': 'yes'}),
            # o `_field` nomeia outro campo opcional e o de fora do modelo
            'code and confirm': (ADD_URL + '?_ajax=1&_field=code,confirm', {'code': 'c-x', 'confirm': 'yes'}),
            # "salvar como novo" pela URL de alterar: a view de cadastro nova trata o envio (edit.py:589-590)
            'save as new': (change_url(existing.pk) + '?_ajax=1&_field=confirm',
                            {'confirm': 'yes', '_saveasnew': '1'}),
        }
        for label, (url, data) in cases.items():
            # o mesmo envio duas vezes: é a repetição que dava 500 pela unicidade quando o registro vazio nascia
            for attempt in (1, 2):
                with self.subTest(case=label, attempt=attempt):
                    before = Gadget.objects.count()
                    self._assert_refused_on_name(self.client.post(url, data), f'{label} #{attempt}')
                    self.assertEqual(Gadget.objects.count(), before, msg=f'{label} #{attempt}: a row was created')

    def test_quickform_post_add_refuses_named_but_empty_required_field(self):
        """AC-9489-1 (controle): o obrigatório nomeado no `_field` e vazio já é recusado, duas vezes seguidas."""
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                before = Gadget.objects.count()
                self._assert_refused_on_name(
                    self.client.post(ADD_URL + '?_ajax=1&_field=name,confirm', {'name': '', 'confirm': 'yes'}),
                    f'named and empty #{attempt}')
                self.assertEqual(Gadget.objects.count(), before, msg='a row was created')
        # pré-condição positiva: com o valor, o mesmo envio grava (a recusa era só da omissão)
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=name,confirm',
                                              {'name': 'filled', 'confirm': 'yes'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))

    def test_quickform_plus_dialog_and_normal_screen_still_refuse_missing_required_field(self):
        """AC-9489-2: o "+" e a tela normal (sem `_field`), sem o valor do obrigatório, seguem recusando o envio."""
        page = self.client.get(ADD_URL, {'_ajax': '1'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        prefix = PREFIX_RE.search(page.content.decode()).group(1)
        for attempt in (1, 2):
            with self.subTest(case='plus dialog', attempt=attempt):
                before = Gadget.objects.count()
                self._assert_refused_on_name(self.client.post(
                    ADD_URL, {f'{prefix}-code': 'c-d', f'{prefix}-confirm': 'yes'},
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest'), 'plus dialog')
                self.assertEqual(Gadget.objects.count(), before, msg='the dialog created a row without the name')
            with self.subTest(case='normal screen', attempt=attempt):
                before = Gadget.objects.count()
                self._assert_refused_on_name(
                    self.client.post(ADD_URL + '?_ajax=1', {'code': 'c-n', 'confirm': 'yes'}), 'normal screen')
                self.assertEqual(Gadget.objects.count(), before, msg='the normal screen created a row')
        # pré-condição positiva: o diálogo com o nome grava (a recusa vinha da omissão, não do envio em si)
        payload = self._json(self.client.post(
            ADD_URL, {f'{prefix}-name': 'ok', f'{prefix}-confirm': 'yes'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest'))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))

    def test_quickform_post_add_keeps_unoffered_required_fields_out(self):
        """AC-9489-3: o excluído e o somente leitura, obrigatórios no modelo, vindos no corpo, não são gravados."""
        payload = self._json(self.client.post(
            ADD_URL + '?_ajax=1&_field=name,confirm',
            {'name': 'with leaks', 'confirm': 'yes', 'hidden': 'leak', 'locked': 'leak'}))
        # pré-condição positiva: o envio vale e grava o que a tela oferece
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        gadget = Gadget.objects.get(pk=payload['obj_id'])
        self.assertEqual(gadget.name, 'WITH LEAKS')
        self.assertEqual(gadget.hidden, 'kept', msg='an excluded required field was saved')
        self.assertEqual(gadget.locked, 'kept', msg='a read-only required field was saved')

    def test_quickform_post_add_saves_unnamed_model_required_field_from_body(self):
        """AC-9489-4: o obrigatório do modelo que o `_field` não nomeia e o corpo traz é gravado, com o ajuste do formulário."""
        payload = self._json(self.client.post(ADD_URL + '?_ajax=1&_field=confirm',
                                              {'name': 'in body', 'confirm': 'yes'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        gadget = Gadget.objects.get(pk=payload['obj_id'])
        # o `clean_name` da classe da tela passou: o campo foi validado e construído pelo formulário normal
        self.assertEqual(gadget.name, 'IN BODY', msg='the unnamed required field must go through the normal form')

    def test_quickform_post_add_ignores_unnamed_optional_fields(self):
        """AC-9489-4: o opcional que o `_field` não nomeia, vindo no corpo, não é gravado; o opcional de fora do modelo, não age."""
        payload = self._json(self.client.post(
            ADD_URL + '?_ajax=1&_field=name,confirm',
            {'name': 'named', 'confirm': 'yes', 'code': 'c-leak', 'notes': 'n-leak', 'keep_notes': 'on'}))
        # pré-condição positiva: o nomeado entra
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        gadget = Gadget.objects.get(pk=payload['obj_id'])
        self.assertEqual(gadget.name, 'NAMED')
        self.assertEqual(gadget.code, '', msg='an unnamed optional field was saved')
        self.assertEqual(gadget.notes, '', msg='an unnamed optional field was saved')
        # o `keep_notes` (opcional, fora do modelo) não nomeado fica fora do formulário: desmarcado ele apagaria
        # as notas nomeadas (GadgetForm.save, fixtureapp/adminx.py:134-136); aqui as notas nomeadas ficam
        payload = self._json(self.client.post(
            ADD_URL + '?_ajax=1&_field=name,confirm,notes', {'name': 'with notes', 'confirm': 'yes', 'notes': 'n-kept'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        self.assertEqual(Gadget.objects.get(pk=payload['obj_id']).notes, 'n-kept',
                         msg='an unnamed optional non-model field acted on the new object')

    def test_quickform_post_change_keeps_required_field_unnamed(self):
        """AC-9455-7: na alteração, o `_field` que não nomeia o obrigatório do modelo não o cobra nem o muda."""
        gadget = self._existing()
        payload = self._json(self.client.post(change_url(gadget.pk) + '?_ajax=1&_field=code', {'code': 'new-code'}))
        self.assertEqual(payload.get('result'), 'success', msg=str(payload))
        state = self._state(gadget)
        self.assertEqual(state['code'], 'new-code', msg='the named field must be saved')
        self.assertEqual((state['name'], state['notes'], state['tags']), ('ORIGINAL', 'n-orig', ['tag-a']),
                         msg='an unnamed field changed on the change screen')

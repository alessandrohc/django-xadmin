# coding=utf-8
"""O botão "+" do formulário rápido atualiza o campo pelo endereço certo e só aparece onde o diálogo abre (#9487).

O "+" de um campo de relação abre o cadastro do modelo relacionado num diálogo e, ao salvar, pede a atualização do
campo (GET ajax com ``_field`` e os itens selecionados) a um endereço que o próprio HTML do botão traz
(``data-refresh-url``). Os testes não montam esse endereço: leem-no no HTML da tela e o pedem como o JS do botão pede
(``quick-form.js:277-282``: o endereço mais os ids, o item novo primeiro, com o cabeçalho ``X-Requested-With``).

Os admins de prova são os do ``fixtureapp``: o ``GadgetAdmin`` (``tags`` → ``Tag`` só na tela de alterar) e o
``BookAdmin`` (``author`` → ``Author``) para o refresh; o ``CrateAdmin`` (``vault`` → ``Vault``, cujo admin não
permite adicionar, ``tag`` → ``Tag``, e os inlines ``Slot`` e ``Crate``) para onde o "+" aparece. O admin que recusa
adicionar ao superusuário nos casos do ``Gadget`` e do ``Book`` é o do próprio modelo com ``remove_permissions =
['add']`` posto por ``mock.patch.object`` (o atributo chega à view mesclada por herança, ``sites.py:519-546``, como no
``test_save_order_permission``).

Comando (no ``docker-project/``):
    docker compose exec -T django bash -lc 'cd /opt/project/packages/django-xadmin && \
        /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_quickform_add_button'

O cliente é montado com ``raise_request_exception=False``: um 500 aparece como status, não como exceção no teste.
"""
import re
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, RequestFactory, TestCase

from test_xadmin.fixtureapp.models import Author, Book, Crate, Gadget, Slot, Tag, Vault
from xadmin.plugins.actions import ACTION_CHECKBOX_NAME
from xadmin.plugins.batch import BatchChangeAction
from xadmin.sites import site

XHR = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


def _perms(*codenames):
    return Permission.objects.filter(content_type__app_label='xadmin_fixture', codename__in=codenames)


def _actor(name, *codenames):
    """Usuário da equipe do xadmin (não superusuário) com só as permissões dadas."""
    user = User.objects.create_user(name, f'{name}@example.com', 'not-a-real-password', is_staff=True)
    user.user_permissions.set(_perms(*codenames))
    return user


def _client(user):
    client = Client(raise_request_exception=False)
    client.force_login(user)
    return client


class _QuickButtons(HTMLParser):
    """Os botões do formulário rápido do HTML (``a[data-quick-action]``), com os atributos já decodificados."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buttons = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and 'data-quick-action' in attrs:
            self.buttons.append({'action': attrs['data-quick-action'], 'for_id': attrs.get('data-for-id'),
                                 'href': attrs.get('href'), 'refresh': attrs.get('data-refresh-url')})


def quick_buttons(html):
    parser = _QuickButtons()
    parser.feed(html)
    parser.close()
    return parser.buttons


def add_buttons(html):
    """Os botões "+" do HTML, por ``data-for-id`` (``id_<campo>``)."""
    return {b['for_id']: b for b in quick_buttons(html) if b['action'] == 'add'}


def field_block(html, name):
    """O bloco do campo como o botão o usa: do contêiner ``id_<campo>_wrap_container`` ao fim do ``select``."""
    start = html.find('id="id_%s_wrap_container"' % name)
    if start < 0:
        return ''
    return html[start:html.find('</select>', start)]


def selected_ids(block):
    return set(re.findall(r'<option value="([^"]*)"[^>]*\bselected\b', block))


def refresh(client, button, ids):
    """O pedido de atualização do botão: o endereço lido no HTML mais os ids, como o JS do botão (quick-form.js:277)."""
    return client.get(button['refresh'] + ','.join(ids), **XHR)


class _ButtonTestCase(TestCase):
    """Atores e objetos de prova; cada teste cria o cliente do ator que usa."""

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser('qb-super', 'qb-super@example.com', 'not-a-real-password')
        cls.tag_saved = Tag.objects.create(name='saved')
        cls.tag_chosen = Tag.objects.create(name='chosen')
        cls.tag_new = Tag.objects.create(name='new')
        cls.gadget = Gadget.objects.create(name='G1')
        cls.gadget.tags.set([cls.tag_saved])
        cls.gadget_change_url = f'/xadmin/xadmin_fixture/gadget/{cls.gadget.pk}/update/'
        cls.author_old = Author.objects.create(name='old author')
        cls.author_new = Author.objects.create(name='new author')
        cls.book = Book.objects.create(author=cls.author_old, title='B1')
        cls.book_change_url = f'/xadmin/xadmin_fixture/book/{cls.book.pk}/update/'
        cls.vault = Vault.objects.create(name='V1')
        cls.crate = Crate.objects.create(name='C1', tag=cls.tag_saved, vault=cls.vault)
        Slot.objects.create(crate=cls.crate, tag=cls.tag_saved)
        # um filho já gravado: quem não pode adicionar o Crate só vê a linha de inline que já existe (sem a linha extra)
        Crate.objects.create(name='C2', parent=cls.crate)
        cls.crate_change_url = f'/xadmin/xadmin_fixture/crate/{cls.crate.pk}/update/'
        # quem pode alterar o Gadget e adicionar o Tag, mas não adicionar o Gadget: a tela de adicionar o recusa
        cls.gadget_changer = _actor('qb-gadget-changer', 'view_gadget', 'change_gadget', 'view_tag', 'add_tag')
        # o mesmo, para o Book e o Author
        cls.book_changer = _actor('qb-book-changer', 'view_book', 'change_book', 'view_author', 'add_author')

    def page(self, client, url):
        response = client.get(url)
        self.assertEqual(response.status_code, 200, msg=f'{url} must open for the actor')
        return response.content.decode()


class RefreshByChangeScreenTests(_ButtonTestCase):
    """O "+" atualiza o campo também para quem a tela de adicionar do modelo da tela recusa (AC-9487-1, -7)."""

    def _assert_refresh_answers_with_the_field(self, client, page_url, name, requested, not_selected, who):
        """O botão do campo existe e o endereço dele responde 200 com o bloco do campo e os itens do pedido selecionados."""
        buttons = add_buttons(self.page(client, page_url))
        button = buttons.get(f'id_{name}')
        self.assertIsNotNone(button, msg=f'{who}: the + button of {name} must be drawn (it is the thing under test)')
        response = refresh(client, button, [str(pk) for pk in requested])
        self.assertEqual(response.status_code, 200,
                         msg=f'{who}: the refresh the + button asks for must answer, not {response.status_code}')
        block = field_block(response.content.decode(), name)
        self.assertTrue(block, msg=f'{who}: the answer must carry the block of the field {name}')
        self.assertEqual(selected_ids(block), {str(pk) for pk in requested},
                         msg=f'{who}: the items of the request must come selected, and only them')
        for pk in not_selected:
            self.assertNotIn(str(pk), selected_ids(block), msg=f'{who}: {pk} is not in the request')

    def test_many_valued_field_refresh_answers_whom_the_add_screen_refuses(self):
        """AC-9487-1: o refresh do "+" do campo de vários valores devolve o bloco do campo a quem a tela de adicionar recusa."""
        requested = [self.tag_new.pk, self.tag_chosen.pk]  # o item novo primeiro, como o JS junta
        with self.subTest(who='without the add permission of the screen model'):
            self._assert_refresh_answers_with_the_field(
                _client(self.gadget_changer), self.gadget_change_url, 'tags', requested, [self.tag_saved.pk],
                'actor without add_gadget')
        # o admin do modelo da tela que não permite adicionar a ninguém recusa até o superusuário
        with mock.patch.object(site._registry[Gadget], 'remove_permissions', ['add'], create=True):
            with self.subTest(who='superuser, admin that does not allow adding'):
                self._assert_refresh_answers_with_the_field(
                    _client(self.superuser), self.gadget_change_url, 'tags', requested, [self.tag_saved.pk],
                    'superuser')

    def test_one_valued_field_refresh_answers_whom_the_add_screen_refuses(self):
        """AC-9487-7: o refresh do "+" do campo de um valor devolve o bloco do campo com o item novo a quem a tela de adicionar recusa."""
        requested = [self.author_new.pk]  # num campo de um valor o botão manda só o item novo (quick-form.js:260-262)
        with self.subTest(who='without the add permission of the screen model'):
            self._assert_refresh_answers_with_the_field(
                _client(self.book_changer), self.book_change_url, 'author', requested, [self.author_old.pk],
                'actor without add_book')
        with mock.patch.object(site._registry[Book], 'remove_permissions', ['add'], create=True):
            with self.subTest(who='superuser, admin that does not allow adding'):
                self._assert_refresh_answers_with_the_field(
                    _client(self.superuser), self.book_change_url, 'author', requested, [self.author_old.pk],
                    'superuser')

    def test_change_screen_answers_the_refresh_the_button_will_be_pointed_at(self):
        """AC-9487-1 (controle): a tela de alterar já devolve o campo com os itens do pedido, o que o botão vai pedir a ela."""
        # a premissa do plano: com o cabeçalho ajax e `_field`, o pedido à tela de alterar põe os itens do pedido em
        # `initial`, que vale sobre o objeto (quickform.py:155-173); sem isto o 200 do teste acima não prova nada
        client = _client(self.gadget_changer)
        response = client.get(self.gadget_change_url, {'_field': 'tags', 'tags': f'{self.tag_new.pk},{self.tag_chosen.pk}'},
                              **XHR)
        self.assertEqual(response.status_code, 200)
        block = field_block(response.content.decode(), 'tags')
        self.assertEqual(selected_ids(block), {str(self.tag_new.pk), str(self.tag_chosen.pk)})
        self.assertNotIn(str(self.tag_saved.pk), selected_ids(block), msg='the saved item is not in the request')


class AddressOfTheAddButtonTests(_ButtonTestCase):
    """O endereço de atualização de quem a tela de adicionar aceita não muda (AC-9487-2, -4, -5) e o "+" só aparece com a permissão (AC-9487-3)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.gadget_adder = _actor('qb-gadget-adder', 'view_gadget', 'change_gadget', 'add_gadget', 'view_tag', 'add_tag')
        cls.book_adder = _actor('qb-book-adder', 'view_book', 'add_book', 'view_author', 'add_author')

    @staticmethod
    def _path(url):
        return url.split('?')[0]

    def test_add_button_keeps_the_add_address_for_whom_the_add_screen_accepts(self):
        """AC-9487-2: quem a tela de adicionar aceita segue com o endereço de adicionar do modelo da tela no "+"."""
        cases = {
            'change screen of the gadget': (self.gadget_adder, self.gadget_change_url, 'id_tags',
                                            '/xadmin/xadmin_fixture/gadget/add/'),
            'add screen of the book': (self.book_adder, '/xadmin/xadmin_fixture/book/add/', 'id_author',
                                       '/xadmin/xadmin_fixture/book/add/'),
        }
        for label, (user, url, field_id, expected) in cases.items():
            with self.subTest(case=label):
                button = add_buttons(self.page(_client(user), url)).get(field_id)
                self.assertIsNotNone(button, msg=f'{label}: the + button must be drawn')
                self.assertEqual(self._path(button['refresh']), expected)

    def test_add_button_keeps_the_add_address_when_the_admin_overrides_has_add_permission_without_arguments(self):
        """AC-9487-2: o admin que sobrescreve `has_add_permission()` sem argumentos segue com o endereço de adicionar."""

        def has_add_permission(self):
            # assinatura mais estrita que a do de `plus_comments` (`*args, **kwargs`, adminx.py:209): a chamada sem argumentos tem de servir
            return self.has_model_perm(self.model, 'add')

        with mock.patch.object(site._registry[Gadget], 'has_add_permission', has_add_permission, create=True):
            button = add_buttons(self.page(_client(self.gadget_adder), self.gadget_change_url)).get('id_tags')
            self.assertIsNotNone(button, msg='the + button must be drawn')
            self.assertEqual(self._path(button['refresh']), '/xadmin/xadmin_fixture/gadget/add/')

    def test_no_add_button_without_the_add_permission_of_the_related_model(self):
        """AC-9487-3: sem a permissão de adicionar o modelo relacionado não há "+", aceite ou não a tela de adicionar do modelo da tela."""
        no_add_tag = {
            'change screen, with add_gadget': (_actor('qb-no-addtag-1', 'view_gadget', 'change_gadget', 'add_gadget', 'view_tag'),
                                               self.gadget_change_url, 'id_tags'),
            'change screen, without add_gadget': (_actor('qb-no-addtag-2', 'view_gadget', 'change_gadget', 'view_tag'),
                                                  self.gadget_change_url, 'id_tags'),
            'add screen of the book, without add_author': (_actor('qb-no-addauthor', 'view_book', 'add_book', 'view_author'),
                                                           '/xadmin/xadmin_fixture/book/add/', 'id_author'),
        }
        for label, (user, url, field_id) in no_add_tag.items():
            with self.subTest(case=label):
                html = self.page(_client(user), url)
                # a pré-condição positiva: o campo existe na tela, só o botão não é desenhado
                self.assertIn(f'id="{field_id}"', html, msg=f'{label}: the field itself must be on the screen')
                self.assertNotIn(field_id, add_buttons(html), msg=f'{label}: no + button without the add permission')

    def test_no_add_button_without_the_add_permission_even_if_the_related_admin_accepts_everybody(self):
        """AC-9487-3: o "+" também some sem a permissão do modelo relacionado quando o admin dele aceita adicionar a qualquer um."""
        # o `has_add_permission()` padrão já confere a permissão do usuário (base.py:746-747), o que esconde a conferência
        # explícita do plugin; este admin do Tag aceita sem olhar a permissão, e só a conferência do plugin segura o botão
        user = _actor('qb-no-addtag-open-admin', 'view_gadget', 'change_gadget', 'view_tag')
        with mock.patch.object(site._registry[Tag], 'has_add_permission', lambda self, *args, **kwargs: True, create=True):
            html = self.page(_client(user), self.gadget_change_url)
            self.assertIn('id="id_tags"', html, msg='the field itself must be on the screen')
            self.assertNotIn('id_tags', add_buttons(html), msg='no + button without the add permission of Tag')
            # controle: quem tem a permissão do Tag segue com o botão sob o mesmo admin
            with_perm = self.page(_client(self.gadget_changer), self.gadget_change_url)
            self.assertIn('id_tags', add_buttons(with_perm), msg='control: the holder of add_tag must get the + button')

    def test_change_button_keeps_the_change_address_of_the_open_object(self):
        """AC-9487-4: o botão de alterar da chave estrangeira segue com o endereço da tela de alterar do objeto aberto."""
        user = _actor('qb-crate-changer', 'view_crate', 'change_crate', 'view_tag', 'change_tag')
        buttons = [b for b in quick_buttons(self.page(_client(user), self.crate_change_url))
                   if b['action'] == 'change' and b['for_id'] == 'id_tag']
        self.assertEqual(len(buttons), 1, msg='the change button of the field tag must be drawn once')
        self.assertEqual(buttons[0]['href'], f'/xadmin/xadmin_fixture/tag/{self.tag_saved.pk}/update/')
        self.assertEqual(self._path(buttons[0]['refresh']), self.crate_change_url,
                         msg='the refresh is the change screen of the open object, not of the related item')

    def test_inline_row_add_button_keeps_the_add_address_of_the_inline_model(self):
        """AC-9487-5: o "+" da linha de inline segue com o endereço de adicionar do modelo do inline, para quem a tela de adicionar dele aceita."""
        # o inline de outro modelo (Slot) e o inline do mesmo modelo do pai (Crate): o objeto da tela é o do pai
        user = _actor('qb-inline-adder', 'view_crate', 'change_crate', 'add_crate', 'view_slot', 'change_slot', 'add_slot',
                      'view_tag', 'add_tag')
        buttons = add_buttons(self.page(_client(user), self.crate_change_url))
        cases = {'slots-0-tag': '/xadmin/xadmin_fixture/slot/add/', 'children-0-tag': '/xadmin/xadmin_fixture/crate/add/'}
        for name, expected in cases.items():
            with self.subTest(row=name):
                button = buttons.get(f'id_{name}')
                self.assertIsNotNone(button, msg=f'the + button of the row field {name} must be drawn')
                self.assertEqual(self._path(button['refresh']), expected)

    def test_inline_row_of_the_same_model_keeps_the_add_address_for_whom_the_add_screen_refuses(self):
        """Robustez: a linha do inline do mesmo modelo do pai não ganha o endereço de alterar do pai (o 403 dela é o follow-up F1)."""
        # sem ID: o AC-9487-5 só promete para quem a tela de adicionar aceita. Aqui o objeto da tela é um `Crate`, como o
        # modelo da linha, então só a exclusão da linha de inline impede o endereço de alterar do PAI (pedir o registro errado)
        user = _actor('qb-inline-changer', 'view_crate', 'change_crate', 'view_tag', 'add_tag')
        button = add_buttons(self.page(_client(user), self.crate_change_url)).get('id_children-0-tag')
        self.assertIsNotNone(button, msg='the + button of the row field must be drawn')
        self.assertEqual(self._path(button['refresh']), '/xadmin/xadmin_fixture/crate/add/')


class NoAddButtonWhereTheDialogIsRefusedTests(_ButtonTestCase):
    """O "+" não é desenhado quando a tela de adicionar do modelo relacionado recusa o usuário (AC-9487-6)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # tem a permissão de adicionar o Vault, mas o admin do Vault não permite adicionar a ninguém
        cls.vault_adder = _actor('qb-vault-adder', 'view_crate', 'change_crate', 'add_crate', 'view_slot', 'change_slot',
                                 'add_slot', 'view_vault', 'add_vault', 'view_tag', 'add_tag')

    def _assert_vault_button_is_not_drawn(self, buttons, vault_id, tag_id, who):
        # controle positivo: o "+" do campo cujo modelo relacionado aceita é desenhado no mesmo HTML
        self.assertIn(tag_id, buttons, msg=f'{who}: the + button of {tag_id} (Tag accepts adding) must be drawn')
        self.assertNotIn(vault_id, buttons, msg=f'{who}: no + button for {vault_id}: the add screen of Vault refuses')

    def test_add_button_is_not_drawn_for_a_related_model_whose_admin_refuses_adding(self):
        """AC-9487-6: o "+" do campo cujo admin relacionado não permite adicionar não é desenhado, na tela de adicionar, na de alterar e na linha de inline."""
        # o ator tem a permissão de adicionar o Vault, então sem a correção o botão é desenhado
        self.assertTrue(self.vault_adder.has_perm('xadmin_fixture.add_vault'), msg='the actor must hold add_vault')
        doors = {
            'add screen': ('/xadmin/xadmin_fixture/crate/add/', 'id_vault', 'id_tag'),
            'change screen': (self.crate_change_url, 'id_vault', 'id_tag'),
            'inline row of another model': (self.crate_change_url, 'id_slots-0-vault', 'id_slots-0-tag'),
            'inline row of the same model': (self.crate_change_url, 'id_children-0-vault', 'id_children-0-tag'),
        }
        for who, user in (('actor with add_vault', self.vault_adder), ('superuser', self.superuser)):
            client = _client(user)
            for door, (url, vault_id, tag_id) in doors.items():
                with self.subTest(who=who, door=door):
                    self._assert_vault_button_is_not_drawn(add_buttons(self.page(client, url)), vault_id, tag_id,
                                                           f'{who}, {door}')

    def _batch_html(self, user):
        """O formulário da alteração em lote do Crate, montado como a lista monta (`get_view_class` + `setup` + `init_action`)."""
        request = RequestFactory().post('/xadmin/xadmin_fixture/crate/', {
            'action': BatchChangeAction.action_name, ACTION_CHECKBOX_NAME: [str(self.crate.pk)]})
        request.user = user
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        option_class = type('CrateBatchOptions', (site.get_registry(Crate),), {'batch_fields': ('vault', 'tag')})
        # nocache: o site guarda a classe mesclada pelo NOME da classe de opções
        action = site.get_view_class(BatchChangeAction, option_class, nocache=True)()
        action.setup(request)
        action.init_action(SimpleNamespace(admin_site=site))
        response = action.do_action(Crate.objects.filter(pk=self.crate.pk))
        return response.render().content.decode()

    def test_add_button_is_not_drawn_in_the_batch_change_form(self):
        """AC-9487-6: na alteração em lote o "+" do campo cujo admin relacionado não permite adicionar também não é desenhado."""
        for who, user in (('actor with add_vault', self.vault_adder), ('superuser', self.superuser)):
            with self.subTest(who=who):
                self._assert_vault_button_is_not_drawn(add_buttons(self._batch_html(user)), 'id_vault', 'id_tag', who)


class AddScreenRefreshTests(_ButtonTestCase):
    """A tela de adicionar do modelo da tela devolve só o campo pedido a quem ela aceita, e recusa quem o admin não deixa adicionar (AC-9487-8)."""

    def test_add_screen_refresh_follows_the_add_screen_decision(self):
        """AC-9487-8: o refresh à tela de adicionar devolve o campo a quem ela aceita e responde 403 quando o admin não permite adicionar."""
        requested = {'_field': 'tags', 'tags': f'{self.tag_new.pk},{self.tag_chosen.pk}'}
        add_url = '/xadmin/xadmin_fixture/gadget/add/'
        superuser = _client(self.superuser)
        # a quem ela aceita: o campo que só a tela de alterar tem, com os itens do pedido selecionados
        accepted = superuser.get(add_url, requested, **XHR)
        self.assertEqual(accepted.status_code, 200, msg='the add screen accepts the superuser: it must answer the field')
        self.assertEqual(selected_ids(field_block(accepted.content.decode(), 'tags')),
                         {str(self.tag_new.pk), str(self.tag_chosen.pk)})
        # o admin que não permite adicionar recusa até o superusuário: a condição da promessa é a da própria tela
        with mock.patch.object(site._registry[Gadget], 'remove_permissions', ['add'], create=True):
            refused = superuser.get(add_url, requested, **XHR)
            self.assertEqual(refused.status_code, 403, msg='the add screen refuses whom the admin does not let add')

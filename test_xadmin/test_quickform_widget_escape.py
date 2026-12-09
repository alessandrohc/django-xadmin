# coding=utf-8
"""O widget de relação do formulário rápido entrega o nome do campo escapado no HTML (#9490).

``RelatedFieldWidgetWrapper.render`` junta o bloco do campo, o widget de dentro, os botões "+" e de
alterar e o que as extensões acrescentam, e devolve tudo em ``mark_safe``. Medido no planejamento: só o
``name`` do ``id="id_%s_wrap_container"`` entrava cru; o widget de dentro e o template dos botões já
escapam. O ``name`` chega por duas portas: o nome do campo do formulário (direto) e o parâmetro de URL
``_field_inline_<campo>`` (``resolve_field_name_if_inline``, que hoje entrega só a primeira letra do valor).

Os ACs de regressão (``SHALL CONTINUE TO``) passam no código de antes e ficam como controle. O HTML é lido
com o ``html.parser`` da biblioteca padrão (atributos decodificados), nunca por trecho de texto: o bloco do
campo lido de volta tem de trazer o nome inteiro, e o HTML entregue não pode ganhar elemento nem atributo
em relação ao de um nome inofensivo.

    python runtests.py test_xadmin.test_quickform_widget_escape
    # no container do projeto host (a partir de docker-project/):
    docker compose exec -T django bash -lc \\
        'cd /opt/project/packages/django-xadmin && /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_quickform_widget_escape'
"""
import urllib.parse
from html.parser import HTMLParser

from django import forms
from django.http import QueryDict
from django.test import SimpleTestCase
from django.utils.safestring import mark_safe

from test_xadmin.fixtureapp.models import Gadget
from xadmin.plugins.quickform import RelatedFieldWidgetWrapper

REL = Gadget._meta.get_field('tags').remote_field
BENIGN = 'field'

# um caso por caractere, a entidade já escrita (a leitura de volta a desfaz se o nome entra cru) e as duas cargas
FIVE_CHARS = ('"', "'", '<', '>', '&')
ENTITY = 'a&quot;b'
ATTRIBUTE_PAYLOAD = 'x" onfocus="alert(1)'
ELEMENT_PAYLOAD = 'a"><img src=x onerror=alert(1)>'
NAMES = FIVE_CHARS + (ENTITY, ATTRIBUTE_PAYLOAD, ELEMENT_PAYLOAD)
# valores do parâmetro de URL: hoje só a primeira letra vira o nome (a expectativa usa o nome que o widget resolveu)
URL_VALUES = FIVE_CHARS + (ENTITY, '"' + ELEMENT_PAYLOAD)

COMMON_NAMES = ('tags', 'parts-0-tags', 'parts.0.tags', 'content_type', 'quickform-xadmin_fixture-gadget-ab12-tags')


class _Tags(HTMLParser):
    """Coleta as tags de abertura do HTML, em ordem, com os atributos já decodificados."""

    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def _parse(body):
    parser = _Tags()
    parser.feed(body)
    parser.close()
    return parser.tags


def _signature(tags):
    """Os elementos e os nomes de atributo, sem os valores: o que o widget monta."""
    return [(tag, tuple(sorted(attrs))) for tag, attrs in tags]


def _widget(request_params='', widget_class=RelatedFieldWidgetWrapper, **overrides):
    """O widget de relação com os dois botões, como o plugin o monta para um campo com permissão."""
    options = dict(add_url='/add/', rel_add_url='/rel-add/', change_url='/change/', rel_change_url='/rel-change/')
    options.update(overrides)
    kwargs = {key: options.pop(key) for key in list(options) if key.startswith('title_i18n_')}
    widget = widget_class(
        forms.Select(choices=[('1', 'a')]), REL, options['add_url'], options['rel_add_url'],
        options['change_url'], options['rel_change_url'], request_params=QueryDict(request_params), **kwargs)
    widget.choices = [('1', 'a')]
    return widget


def _render(name, **kwargs):
    return _widget(**kwargs).render(name, None)


def _container(tags):
    """O bloco do campo: o segundo `div` (o primeiro é o contêiner do grupo de entrada)."""
    divs = [attrs for tag, attrs in tags if tag == 'div']
    assert len(divs) >= 2, f'the widget must open at least two divs, got {len(divs)}'
    return divs[1]


class _ExtraOutputWidget(RelatedFieldWidgetWrapper):
    """Extensão do widget que acrescenta HTML próprio ao campo, já marcado como seguro."""

    def render_extra_output(self, name, value, **kwargs):
        return [mark_safe('<button type="button" class="ext-btn" data-ext="1">ext</button>')]


class QuickFormWidgetEscapeTests(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reference = _signature(_parse(_render(BENIGN)))
        # pré-condição dos asserts de estrutura: o widget de referência monta mesmo os dois botões
        assert len(cls.reference) >= 8, f'the reference render looks empty: {cls.reference}'

    def assertEscapedBlock(self, body, expected_name, msg):
        """O bloco do campo traz o nome inteiro e o HTML não ganhou elemento nem atributo."""
        tags = _parse(body)
        self.assertEqual(
            _container(tags).get('id'), f'id_{expected_name}_wrap_container',
            msg=f'{msg}: the block id read back must carry the whole name')
        self.assertEqual(
            _signature(tags), self.reference,
            msg=f'{msg}: the widget must not gain elements or attributes')

    def test_render_with_dangerous_field_name_writes_the_name_only_as_text_in_the_block_id(self):
        """AC-9490-1: o nome recebido direto sai só como texto no identificador do bloco."""
        for name in NAMES:
            with self.subTest(door='direct', name=name):
                self.assertEscapedBlock(_render(name), name, msg=f'direct name {name!r}')

    def test_render_with_dangerous_url_parameter_writes_the_new_name_only_as_text_in_the_block_id(self):
        """AC-9490-1: o nome posto no lugar pelo parâmetro de URL sai só como texto no identificador."""
        for value in URL_VALUES:
            with self.subTest(door='url', value=value):
                query = '_field_inline_' + BENIGN + '=' + urllib.parse.quote(value, safe='')
                widget = _widget(request_params=query)
                resolved = widget.resolve_field_name_if_inline(BENIGN)
                # pré-condição: o parâmetro de URL realmente trocou o nome (senão o caso não passa pela porta)
                self.assertNotEqual(resolved, BENIGN, msg=f'the URL parameter must rename the field for {value!r}')
                self.assertEscapedBlock(widget.render(BENIGN, None), resolved, msg=f'url value {value!r}')

    def test_render_with_common_field_name_keeps_the_block_id(self):
        """AC-9490-2: um nome sem os caracteres perigosos continua gerando `id_<nome>_wrap_container`."""
        for name in COMMON_NAMES:
            with self.subTest(name=name):
                self.assertEqual(
                    _container(_parse(_render(name))).get('id'), f'id_{name}_wrap_container',
                    msg=f'the block id of {name!r} must stay id_<name>_wrap_container')

    def test_render_with_markup_in_title_and_urls_keeps_each_piece_escaped_in_the_buttons(self):
        """AC-9490-3: título e endereços (adicionar, alterar, atualização) com marcação saem escapados."""
        evil = '"><u>x</u>'
        # (opção do widget, o botão, o atributo que a traz, o que o atributo lido de volta tem de ser)
        pieces = (
            # o título leva aspas que fecham o atributo e um elemento: sem escape, o `title` se parte e o `<u>` vira elemento
            ('title_i18n_add', 'add', 'title', evil + ' %s'),
            ('title_i18n_change', 'change', 'title', evil + ' %s'),
            ('add_url', 'add', 'href', '/add/' + evil),
            ('change_url', 'change', 'href', '/change/' + evil),
            ('rel_add_url', 'add', 'data-refresh-url', '/rel-add/' + evil),
            ('rel_change_url', 'change', 'data-refresh-url', '/rel-change/' + evil),
        )
        for option, action, attribute, value in pieces:
            with self.subTest(piece=option):
                tags = _parse(_render(BENIGN, **{option: value}))
                self.assertEqual(_signature(tags), self.reference,
                                 msg=f'{option}: the markup must not create elements or attributes')
                button = [attrs for tag, attrs in tags if tag == 'a' and attrs.get('data-quick-action') == action]
                self.assertEqual(len(button), 1, msg=f'{option}: exactly one {action} button expected')
                got = button[0].get(attribute)
                self.assertIsNotNone(got, msg=f'{option}: the {attribute} attribute must exist')
                if attribute == 'title':
                    # o título é `<value> % verbose_name`: o texto com a marcação, lido de volta, tem de estar inteiro
                    self.assertTrue(got.startswith(evil + ' '),
                                    msg=f'{option}: the title must keep the markup as text, got {got!r}')
                else:
                    self.assertTrue(got.startswith(value),
                                    msg=f'{option}: the {attribute} must keep the markup as text, got {got!r}')

    def test_render_keeps_the_html_an_extension_adds_to_the_field_unescaped(self):
        """AC-9490-4: o HTML que a extensão acrescenta, já marcado como seguro, entra como elemento."""
        tags = _parse(_widget(widget_class=_ExtraOutputWidget).render(BENIGN, None))
        extension = [attrs for tag, attrs in tags if tag == 'button' and attrs.get('data-ext') == '1']
        self.assertEqual(len(extension), 1,
                         msg='the safe HTML of the extension must reach the field as an element, not as text')
        # controle: sem a extensão, o widget não traz esse elemento (o teste distingue elemento de texto escapado)
        plain = _parse(_render(BENIGN))
        self.assertFalse([1 for tag, attrs in plain if tag == 'button'],
                         msg='the plain widget must not carry the extension button')

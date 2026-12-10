# coding=utf-8
"""Two models with a plain FK, so an inline admin has a reverse relation to walk."""
import uuid

from django.conf import settings
from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100)
    # Deliberately NOT in AuthorAdmin.list_display: this is the stand-in for
    # User.password in the #7369 leak. If it ever reaches a response, the
    # ?_fields= filter is not doing its job.
    secret = models.CharField(max_length=100, default='top-secret-value')
    # Two booleans so the list filter can be exercised on both sides of nullability:
    # only the nullable one should offer the "Unknown" choice.
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(null=True, default=None)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Book(models.Model):
    author = models.ForeignKey(Author, on_delete=models.CASCADE, related_name='books')
    title = models.CharField(max_length=100)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.title


class DummyModel(models.Model):
    """Plain model for the auditlog suite, ported from tests/xtests/auditlog.

    AuditLog logs against whatever object it is handed; this exists so those tests
    have something to log without dragging the admin registration of Author into it.
    """
    name = models.CharField(max_length=64)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Ranked(models.Model):
    """Integer key with an order column: what the ``save-order`` route and the batch action need (#8930).

    ``RankedAdmin.list_order_field`` turns the sortable list on; the ``mark_seen`` action
    renames the selected rows, so a test can tell whether the action ran and on which rows.
    """
    name = models.CharField(max_length=100)
    position = models.IntegerField(default=0)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Tag(models.Model):
    """UUID key: the batch action must keep accepting a valid UUID selection (#8930)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class RankedUuid(models.Model):
    """UUID key with an order column: the sortable list of a model whose key is not an integer (#8986).

    ``Ranked`` covers the integer key and ``Tag`` the UUID key without sorting; this is the
    one that has both, so the ``save-order`` route can be exercised with UUID ids.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    position = models.IntegerField(default=0)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Note(models.Model):
    """Integer key with an owner: the admin only shows each user the rows they own (#8985).

    ``NoteAdmin.user_can_access_owned_objects_only`` narrows the admin's ``queryset()`` to
    ``owner=<the user>``, so a row can exist and still not be one the admin shows to a given
    user: what the selection of the export must never reach.
    """
    name = models.CharField(max_length=100)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Gadget(models.Model):
    """O admin de prova do formulário rápido (#9455): a tela normal limita o que se grava.

    ``GadgetAdmin`` exclui ``hidden``, deixa ``locked`` só de leitura e só mostra ``tags`` na tela de
    alterar; ``GadgetForm`` ajusta o ``name`` e exige o ``confirm`` (campo fora do modelo) só no
    cadastro. O envio com ``_field`` não pode gravar o que a tela normal não grava.
    """
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=100, blank=True, default='')
    notes = models.CharField(max_length=100, blank=True, default='')
    hidden = models.CharField(max_length=100, default='kept')
    locked = models.CharField(max_length=100, default='kept')
    tags = models.ManyToManyField(Tag, blank=True, related_name='+')

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Part(models.Model):
    """Inline de ``GadgetAdmin`` (#9245): o que a tela de alterar do ``Gadget`` grava junto com ele.

    O ``related_name`` dá o prefixo padrão da tela normal (``parts``); o formulário rápido usa o
    ``quickformset-parts-<hash>``. Os testes do ``AC-9245-23`` a ``-27`` dão a cada ator uma permissão
    diferente neste modelo (alterar, só ver, só adicionar, só excluir).
    """
    gadget = models.ForeignKey(Gadget, on_delete=models.CASCADE, related_name='parts')
    label = models.CharField(max_length=50)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.label


class Label(models.Model):
    """Segundo inline de ``GadgetAdmin`` (#9245): o caso misto, em que o envio traz os dados de um inline e não os do outro."""
    gadget = models.ForeignKey(Gadget, on_delete=models.CASCADE, related_name='labels')
    text = models.CharField(max_length=50)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.text


class Vault(models.Model):
    """Modelo relacionado cujo admin não permite adicionar a ninguém (#9487), como os de comentários e de diretórios do produto.

    ``VaultAdmin.remove_permissions = ['add']``: a tela de adicionar dele responde 403 até ao superusuário, então o
    botão "+" de um campo que aponta para cá não pode ser desenhado.
    """
    name = models.CharField(max_length=100)

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Crate(models.Model):
    """Modelo da tela do botão "+" por permissão (#9487): um campo para o modelo que recusa adicionar e outro para o que aceita.

    ``vault`` aponta para o ``Vault`` (admin sem a permissão de adicionar) e ``tag`` para o ``Tag`` (aceita); ``tag`` está
    entre os campos de alteração rápida do ``CrateAdmin``. ``parent`` deixa o ``Crate`` ser inline dele mesmo (o inline
    do mesmo modelo do pai) e ``Slot`` é o inline de outro modelo.
    """
    name = models.CharField(max_length=100)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    vault = models.ForeignKey(Vault, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    tag = models.ForeignKey(Tag, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return self.name


class Slot(models.Model):
    """Inline de ``CrateAdmin`` (#9487): a linha tem campos de relação para um modelo que recusa e para um que aceita."""
    crate = models.ForeignKey(Crate, on_delete=models.CASCADE, related_name='slots')
    vault = models.ForeignKey(Vault, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    tag = models.ForeignKey(Tag, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        app_label = 'xadmin_fixture'

    def __str__(self):
        return 'slot %s' % self.pk

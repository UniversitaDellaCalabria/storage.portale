from django.contrib.auth import get_user_model
from django.db import models
from django.utils.translation import get_language
from generics.validators import validate_file_size, validate_image_file_extension

from .settings import laboratories_media_path
import json


def _by_lang(it, en):
    """Testo nella lingua corrente, con fallback sull'italiano."""
    lang = (get_language() or "it")[:2]
    return en if lang != "it" and en else it


class LaboratorioInfrastruttura(models.Model):
    id = models.BigAutoField(db_column="ID", primary_key=True)
    nome = models.CharField(db_column="NOME", max_length=100, blank=True, null=True)
    descrizione_it = models.TextField(
        db_column="DESCRIZIONE_IT", blank=False, null=False
    )
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    def __str__(self):  # pragma: no cover
        return self.descrizione_it

    class Meta:
        managed = False
        db_table = "LABORATORIO_INFRASTRUTTURA"


class LaboratorioTipologiaAttivita(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    descrizione_it = models.TextField(
        db_column="DESCRIZIONE_IT", blank=False, null=False
    )
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    def __str__(self):
        return _by_lang(self.descrizione_it, self.descrizione_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_TIPO_ATTIVITA"


class AmbitiS3(models.Model):
    """Aree di innovazione della S3 Calabria 2021-2027."""

    id = models.PositiveSmallIntegerField(db_column="ID", primary_key=True)
    codice = models.CharField(db_column="CODICE", max_length=8, unique=True)
    denominazione_it = models.CharField(
        db_column="DENOMINAZIONE_IT", max_length=200, unique=True
    )
    denominazione_en = models.CharField(
        db_column="DENOMINAZIONE_EN", max_length=200, blank=True, null=True
    )
    descrizione_it = models.CharField(
        db_column="DESCRIZIONE_IT", max_length=400, blank=True, null=True
    )
    descrizione_en = models.CharField(
        db_column="DESCRIZIONE_EN", max_length=400, blank=True, null=True
    )
    attivo = models.BooleanField(db_column="ATTIVO", default=True)

    def __str__(self):
        return _by_lang(self.denominazione_it, self.denominazione_en) or ""

    class Meta:
        managed = False
        db_table = "AMBITI"


class TraiettorieS3(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    ambito = models.ForeignKey(
        "AmbitiS3",
        models.PROTECT,
        db_column="ID_AMBITO",
    )
    numero = models.PositiveSmallIntegerField(db_column="NUMERO")
    codice = models.CharField(db_column="CODICE", max_length=12, unique=True)
    denominazione_it = models.CharField(db_column="DENOMINAZIONE_IT", max_length=400)
    denominazione_en = models.CharField(
        db_column="DENOMINAZIONE_EN", max_length=400, blank=True, null=True
    )
    attiva = models.BooleanField(db_column="ATTIVA", default=True)

    def __str__(self):
        name = _by_lang(self.denominazione_it, self.denominazione_en) or ""
        return f"{self.codice} - {name}" if self.codice else name

    class Meta:
        managed = False
        db_table = "TRAIETTORIE"
        unique_together = (("ambito", "numero"),)


class LaboratorioDatiBase(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    descrizione = models.TextField(db_column="DESCRIZIONE", blank=True, null=True)
    nome_laboratorio = models.CharField(
        db_column="NOME_LABORATORIO", max_length=400, blank=False, null=True
    )
    acronimo = models.CharField(
        db_column="ACRONIMO", max_length=100, blank=True, null=True
    )
    logo_laboratorio = models.CharField(
        db_column="LOGO_LABORATORIO", max_length=400, blank=True, null=True
    )
    altre_strutture_riferimento = models.CharField(
        db_column="ALTRE_STRUTTURE_RIFERIMENTO", max_length=400, blank=True, null=True
    )
    descr_altre_strutture_riferimento_it = models.TextField(
        db_column="DESCR_ALTRE_STRUTTURE_RIFERIMENTO_IT", blank=True, null=True
    )
    descr_altre_strutture_riferimento_en = models.TextField(
        db_column="DESCR_ALTRE_STRUTTURE_RIFERIMENTO_EN", blank=True, null=True
    )
    ambito_s3_prevalente = models.ForeignKey(
        "AmbitiS3",
        models.SET_NULL,
        db_column="ID_AMBITO_S3_PREVALENTE",
        blank=True,
        null=True,
    )
    tipologia = models.CharField(
        db_column="TIPOLOGIA", max_length=100, blank=True, null=True
    )
    infrastruttura_riferimento = models.ForeignKey(
        "LaboratorioInfrastruttura",
        models.SET_NULL,
        db_column="ID_INFRASTRUTTURA_RIFERIMENTO",
        blank=True,
        null=True,
    )
    nome_file_logo = models.FileField(
        upload_to=laboratories_media_path,
        validators=[validate_image_file_extension, validate_file_size],
        db_column="NOME_FILE_LOGO",
        max_length=1000,
        blank=True,
        null=True,
    )
    visibile = models.BooleanField(db_column="VISIBILE", default=False)
    dt_mod = models.DateTimeField(db_column="DT_MOD", blank=True, null=True)
    user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="laboratories_new_datibase_set",
    )

    def __str__(self):
        return self.nome_laboratorio or f"Laboratorio {self.pk}"

    class Meta:
        managed = False
        db_table = "LABORATORIO_DATI_BASE"


class LaboratorioDatiErc1(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI",
        blank=True,
        null=True,
    )
    ricerca_erc1 = models.ForeignKey(
        "research_lines.RicercaErc1",
        models.PROTECT,
        db_column="ID_RICERCA_ERC1",
        blank=True,
        null=True,
        related_name="laboratories_new_erc1",
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="laboratories_new_datierc1_set",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_DATI_ERC1"


class LaboratorioAnagraficaUbicazioni(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    edificio = models.CharField(db_column="EDIFICIO", max_length=200)
    piano = models.CharField(db_column="PIANO", max_length=100)
    superficie_mq = models.DecimalField(
        db_column="SUPERFICIE_MQ",
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    descrizione = models.TextField(db_column="DESCRIZIONE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    def __str__(self):
        return f"{self.edificio} - {self.piano}"

    class Meta:
        managed = False
        db_table = "LABORATORIO_ANAGRAFICA_UBICAZIONI"


class LaboratorioUbicazione(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI_BASE",
        blank=True,
        null=True,
    )
    anagrafica_ubicazione = models.ForeignKey(
        "LaboratorioAnagraficaUbicazioni",
        models.SET_NULL,
        db_column="ID_LABORATORIO_ANAGRAFICA_UBICAZIONI",
        blank=True,
        null=True,
    )
    edificio = models.CharField(
        db_column="EDIFICIO", max_length=200, blank=False, null=True
    )
    piano = models.CharField(db_column="PIANO", max_length=100, blank=False, null=True)
    sede_principale = models.CharField(
        db_column="SEDE_PRINCIPALE", max_length=10, blank=False, null=True
    )
    note = models.TextField(db_column="NOTE", blank=True, null=True)
    path_file_planimetria = models.CharField(
        db_column="PATH_FILE_PLANIMETRIA", max_length=200, blank=True, null=True
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_UBICAZIONE"


class LaboratorioServizi(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI_BASE",
        blank=True,
        null=True,
    )
    traiettoria_s3 = models.ForeignKey(
        "TraiettorieS3",
        models.CASCADE,
        db_column="ID_TRAIETTORIA_S3",
        blank=True,
        null=True,
    )
    laboratorio_anagrafica_servizi = models.ForeignKey(
        "LaboratorioAnagraficaServizi",
        models.CASCADE,
        db_column="ID_LABORATORIO_ANAGRAFICA_SERVIZI",
        blank=True,
        null=True,
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    costo_interni = models.DecimalField(
        db_column="COSTO_INTERNI",
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    costo_esterni = models.DecimalField(
        db_column="COSTO_ESTERNI",
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    descrizione_it = models.TextField(db_column="DESCRIZIONE_IT", blank=True, null=True)
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    parole_chiavi = models.TextField(db_column="PAROLE_CHIAVI", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_SERVIZI"


class LaboratorioRuolo(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    descr_ruolo_it = models.CharField(
        db_column="DESCR_RUOLO_IT", max_length=2000, blank=True, null=True
    )
    descr_ruolo_en = models.CharField(
        db_column="DESCR_RUOLO_EN", max_length=2000, blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    def __str__(self):
        return _by_lang(self.descr_ruolo_it, self.descr_ruolo_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_RUOLO"


class LaboratorioResponsabile(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI",
        blank=True,
        null=True,
    )
    matricola_personale = models.ForeignKey(
        "addressbook.Personale",
        models.CASCADE,
        db_column="ID_PERSONALE_MATRICOLA",
        blank=True,
        null=True,
        to_field="matricola",
    )
    laboratorio_ruolo = models.ForeignKey(
        "LaboratorioRuolo",
        models.CASCADE,
        db_column="ID_LABORATORIO_RUOLO",
        blank=True,
        null=True,
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_RESPONSABILE"


class LaboratorioDipartimenti(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI",
        blank=True,
        null=True,
    )
    didattica_dipartimento = models.ForeignKey(
        "structures.DidatticaDipartimento",
        models.CASCADE,
        db_column="ID_DIDATTICA_DIPARTIMENTO",
        blank=True,
        null=True,
    )
    descr_dip_lab = models.CharField(
        db_column="DESCR_DIP_LAB", max_length=400, blank=True, null=True
    )
    principale = models.BooleanField(db_column="PRINCIPALE", blank=True, null=True)
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_DIPARTIMENTI"


class LaboratorioAnagraficaServizi(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    nome_servizio_it = models.TextField(
        db_column="NOME_SERVIZIO_IT", blank=True, null=True
    )
    nome_servizio_en = models.TextField(
        db_column="NOME_SERVIZIO_EN", blank=True, null=True
    )
    descrizione_servizio_it = models.TextField(
        db_column="DESCRIZIONE_SERVIZIO_IT", blank=True, null=True
    )
    descrizione_servizio_en = models.TextField(
        db_column="DESCRIZIONE_SERVIZIO_EN", blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    def __str__(self):
        name = _by_lang(self.nome_servizio_it, self.nome_servizio_en) or ""
        return name if len(name) <= 120 else f"{name[:117]}..."

    class Meta:
        managed = False
        db_table = "LABORATORIO_ANAGRAFICA_SERVIZI"


class LaboratorioAffiliati(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI",
        blank=True,
        null=True,
    )
    matricola_personale = models.ForeignKey(
        "addressbook.Personale",
        models.CASCADE,
        db_column="ID_PERSONALE_MATRICOLA",
        blank=True,
        null=True,
        to_field="matricola",
    )
    nome_cognome = models.CharField(
        db_column="NOME_COGNOME", max_length=200, blank=True, null=True
    )
    ente_provenienza = models.CharField(
        db_column="ENTE_PROVENIENZA", max_length=400, blank=True, null=True
    )
    laboratorio_ruolo = models.ForeignKey(
        "LaboratorioRuolo",
        models.CASCADE,
        db_column="ID_LABORATORIO_RUOLO",
        blank=True,
        null=True,
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_AFFILIATI"


# --------------------------------------------------------------------------
# Attrezzature
# --------------------------------------------------------------------------


class LaboratorioContestoFondo(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    descrizione_it = models.CharField(
        db_column="DESCRIZIONE_IT", max_length=400, blank=True, null=True
    )
    descrizione_en = models.CharField(
        db_column="DESCRIZIONE_EN", max_length=400, blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        return _by_lang(self.descrizione_it, self.descrizione_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_CONTESTO_FONDO"


class LaboratorioFondo(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    nome_fondo_it = models.CharField(db_column="NOME_FONDO_IT", max_length=500)
    nome_fondo_en = models.CharField(
        db_column="NOME_FONDO_EN", max_length=500, blank=True, null=True
    )
    laboratorio_contesto_fondo = models.ForeignKey(
        LaboratorioContestoFondo,
        models.SET_NULL,
        db_column="ID_LABORATORIO_CONTESTO_FONDO",
        blank=True,
        null=True,
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        name = (_by_lang(self.nome_fondo_it, self.nome_fondo_en) or "").strip()
        if self.laboratorio_contesto_fondo:
            return f"{name} ({self.laboratorio_contesto_fondo})"
        return name

    class Meta:
        managed = False
        db_table = "LABORATORIO_FONDO"


class LaboratorioTipoRischio(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    tipo_rischio_it = models.CharField(
        db_column="TIPO_RISCHIO_IT", max_length=500, blank=True, null=True
    )
    tipo_rischio_en = models.CharField(
        db_column="TIPO_RISCHIO_EN", max_length=500, blank=True, null=True
    )
    descrizione_it = models.TextField(db_column="DESCRIZIONE_IT", blank=True, null=True)
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        return _by_lang(self.tipo_rischio_it, self.tipo_rischio_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_TIPO_RISCHIO"


class LaboratorioAnagraficaAttrezzature(models.Model):
    """Scheda dell'attrezzatura (catalogo); l'assegnazione al laboratorio e'
    in LaboratorioAttrezzature, i progetti di acquisto in
    LaboratorioAttrezzaturaProgetto, le manutenzioni in
    LaboratorioAttrezzatureManutenzioni."""

    id = models.AutoField(db_column="ID", primary_key=True)
    descrizione_it = models.TextField(db_column="DESCRIZIONE_IT", blank=True, null=True)
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    marca = models.CharField(db_column="MARCA", max_length=200, blank=True, null=True)
    modello = models.CharField(
        db_column="MODELLO", max_length=200, blank=True, null=True
    )
    serial_number = models.CharField(
        db_column="SERIAL_NUMBER", max_length=200, blank=True, null=True
    )
    anno_acquisizione = models.PositiveIntegerField(
        db_column="ANNO_ACQUISIZIONE", blank=True, null=True
    )
    numero_inventario = models.IntegerField(
        db_column="NUMERO_INVENTARIO", unique=True, blank=True, null=True
    )
    # laboratorio responsabile dell'attrezzatura (non necessariamente quello
    # in cui e' assegnata, vedi LaboratorioAttrezzature)
    laboratorio_responsabile = models.ForeignKey(
        LaboratorioDatiBase,
        models.SET_NULL,
        db_column="ID_LABORATORIO_RESPONSABILE",
        blank=True,
        null=True,
        related_name="attrezzature_responsabile",
    )
    localizzazione_in_lab = models.CharField(
        db_column="LOCALIZZAZIONE_IN_LAB", max_length=200, blank=True, null=True
    )
    flag_presidio_sicurezza = models.BooleanField(
        db_column="FLAG_PRESIDIO_SICUREZZA", blank=True, null=True
    )
    valore = models.DecimalField(
        db_column="VALORE", max_digits=20, decimal_places=2, blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    @property
    def quota_assegnata(self):
        """Somma delle quote di proprieta' dei progetti (usa il prefetch se c'e')."""
        return sum(p.quota_proprieta or 0 for p in self.progetti.all())

    @property
    def quota_libera(self):
        """Quota non ancora assegnata a nessun progetto (0-100)."""
        return max(100 - self.quota_assegnata, 0)

    def __str__(self):
        return _by_lang(self.descrizione_it, self.descrizione_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_ANAGRAFICA_ATTREZZATURE"


class LaboratorioAttrezzature(models.Model):
    """Attrezzatura assegnata al laboratorio (con ubicazione e periodo)."""

    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI_BASE",
        blank=True,
        null=True,
    )
    anagrafica_attrezzature = models.ForeignKey(
        LaboratorioAnagraficaAttrezzature,
        models.PROTECT,
        db_column="ID_LABORATORIO_ANAGRAFICA_ATTREZZATURE",
        blank=True,
        null=True,
        related_name="assegnazioni",
    )
    anagrafica_ubicazione = models.ForeignKey(
        LaboratorioAnagraficaUbicazioni,
        models.SET_NULL,
        db_column="ID_LABORATORIO_ANAGRAFICA_UBICAZIONI",
        blank=True,
        null=True,
        related_name="+",
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    note = models.TextField(db_column="NOTE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_ATTREZZATURE"


class LaboratorioAttrezzatureRischi(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_attrezzature = models.ForeignKey(
        LaboratorioAttrezzature,
        models.CASCADE,
        db_column="ID_LABORATORIO_ATTREZZATURE",
        related_name="rischi",
    )
    tipo_rischio = models.ForeignKey(
        LaboratorioTipoRischio,
        models.CASCADE,
        db_column="ID_TIPO_RISCHIO",
        related_name="+",
    )
    # nel DB e' un TIMESTAMP NOT NULL
    dt_mod = models.DateTimeField(db_column="DT_MOD", auto_now=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_ATTREZZATURE_RISCHI"


class LaboratorioSnapshot(models.Model):
    id = models.AutoField(primary_key=True, db_column="ID")
    laboratorio_id = models.IntegerField(db_column="ID_LABORATORIO_DATI_BASE")
    json_laboratorio = models.TextField(db_column="JSON_LABORATORIO")
    data_inizio_validita = models.DateField(db_column="DATA_INIZIO_VALIDITA")
    data_fine_validita = models.DateField(
        db_column="DATA_FINE_VALIDITA", null=True, blank=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", null=True, blank=True)
    id_user_mod = models.IntegerField(db_column="id_user_mod", null=True, blank=True)

    class Meta:
        managed = False
        db_table = "LABORATORIO_SNAPSHOT"

    @property
    def data(self):
        return json.loads(self.json_laboratorio)


# --------------------------------------------------------------------------
# Progetti di acquisto delle attrezzature
# --------------------------------------------------------------------------


class LaboratorioTipoProgetto(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    descrizione_it = models.CharField(db_column="DESCRIZIONE_IT", max_length=200)
    descrizione_en = models.CharField(
        db_column="DESCRIZIONE_EN", max_length=200, blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        return _by_lang(self.descrizione_it, self.descrizione_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_TIPO_PROGETTO"


class LaboratorioAnagraficaProgetto(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    nome_progetto = models.CharField(db_column="NOME_PROGETTO", max_length=400)
    cup = models.CharField(db_column="CUP", max_length=100, blank=True, null=True)
    laboratorio_fondo = models.ForeignKey(
        LaboratorioFondo,
        models.SET_NULL,
        db_column="ID_LABORATORIO_FONDO",
        blank=True,
        null=True,
    )
    tipo_progetto = models.ForeignKey(
        LaboratorioTipoProgetto,
        models.PROTECT,
        db_column="ID_LABORATORIO_TIPO_PROGETTO",
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        return f"{self.nome_progetto} (CUP {self.cup})" if self.cup else self.nome_progetto

    class Meta:
        managed = False
        db_table = "LABORATORIO_ANAGRAFICA_PROGETTO"


class LaboratorioAttrezzaturaProgetto(models.Model):
    """Progetto con cui e' stata acquistata un'attrezzatura e quota di proprieta'."""

    id = models.AutoField(db_column="ID", primary_key=True)
    anagrafica_attrezzatura = models.ForeignKey(
        LaboratorioAnagraficaAttrezzature,
        models.CASCADE,
        db_column="ID_LABORATORIO_ANAGRAFICA_ATTREZZATURA",
        blank=True,
        null=True,
        related_name="progetti",
    )
    anagrafica_progetto = models.ForeignKey(
        LaboratorioAnagraficaProgetto,
        models.PROTECT,
        db_column="ID_LABORATORIO_ANAGRAFICA_PROGETTO",
        blank=True,
        null=True,
        related_name="+",
    )
    quota_proprieta = models.PositiveSmallIntegerField(
        db_column="QUOTA_PROPRIETA", blank=True, null=True
    )
    # nel DB e' un INT(11), non una data: non viene valorizzato
    dt_mod = models.IntegerField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_ANAG_ATTREZZATURA_PROGETTO"


# --------------------------------------------------------------------------
# Manutenzioni delle attrezzature
# --------------------------------------------------------------------------


class LaboratorioTipoManutenzione(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    tipo = models.CharField(db_column="TIPO", max_length=100, blank=True, null=True)
    descrizione_it = models.TextField(db_column="DESCRIZIONE_IT", blank=True, null=True)
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        return self.tipo or _by_lang(self.descrizione_it, self.descrizione_en) or ""

    class Meta:
        managed = False
        db_table = "LABORATORIO_TIPO_MANUTENZIONE"


class LaboratorioAttrezzatureManutenzioni(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    anagrafica_attrezzature = models.ForeignKey(
        LaboratorioAnagraficaAttrezzature,
        models.CASCADE,
        db_column="ID_LABORATORIO_CATALOGO_ATTREZZATURE",
        blank=True,
        null=True,
        related_name="manutenzioni",
    )
    tipo_manutenzione = models.ForeignKey(
        LaboratorioTipoManutenzione,
        models.PROTECT,
        db_column="ID_LABORATORIO_TIPO_MANUTENZIONE",
        blank=True,
        null=True,
        related_name="+",
    )
    data_prevista = models.DateField(db_column="DATA_PREVISTA", blank=True, null=True)
    data_effettiva = models.DateField(db_column="DATA_EFFETTIVA", blank=True, null=True)
    descrizione = models.TextField(db_column="DESCRIZIONE", blank=True, null=True)
    # ente che effettua la manutenzione/taratura
    ente = models.CharField(db_column="ENTE", max_length=1000, blank=True, null=True)
    costo = models.DecimalField(
        db_column="COSTO", max_digits=10, decimal_places=2, blank=True, null=True
    )
    doc_certificazione = models.CharField(
        db_column="DOC_CERTIFICAZIONE", max_length=1000, blank=True, null=True
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_ATTREZZATURE_MANUTENZIONI"


# --------------------------------------------------------------------------
# Accreditamenti dei servizi
# --------------------------------------------------------------------------


class LaboratorioTipoAccreditamento(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    tipo = models.CharField(db_column="TIPO", max_length=100, blank=True, null=True)
    ente = models.CharField(db_column="ENTE", max_length=1000, blank=True, null=True)
    descrizione_it = models.TextField(db_column="DESCRIZIONE_IT", blank=True, null=True)
    descrizione_en = models.TextField(db_column="DESCRIZIONE_EN", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    def __str__(self):
        name = self.tipo or _by_lang(self.descrizione_it, self.descrizione_en) or ""
        return f"{name} ({self.ente})" if self.ente else name

    class Meta:
        managed = False
        db_table = "LABORATORIO_TIPO_ACCREDITAMENTO"


class LaboratorioServiziAccreditamento(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    tipo_accreditamento = models.ForeignKey(
        LaboratorioTipoAccreditamento,
        models.PROTECT,
        db_column="ID_LABORATORIO_TIPO_ACCREDITAMENTO",
        blank=True,
        null=True,
        related_name="+",
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_scadenza = models.DateField(db_column="DATA_SCADENZA", blank=True, null=True)
    laboratorio_servizi = models.ForeignKey(
        LaboratorioServizi,
        models.CASCADE,
        db_column="ID_LABORATORIO_SERVIZI",
        blank=True,
        null=True,
        related_name="accreditamenti",
    )
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_SERVIZI_ACCREDITAMENTO"


# --------------------------------------------------------------------------
# Comitato di gestione
# --------------------------------------------------------------------------


class LaboratorioComitatoGestione(models.Model):
    id = models.AutoField(db_column="ID", primary_key=True)
    laboratorio_dati_base = models.ForeignKey(
        LaboratorioDatiBase,
        models.CASCADE,
        db_column="ID_LABORATORIO_DATI",
        blank=True,
        null=True,
    )
    matricola_personale = models.ForeignKey(
        "addressbook.Personale",
        models.CASCADE,
        db_column="ID_PERSONALE_MATRICOLA",
        blank=True,
        null=True,
        to_field="matricola",
        related_name="+",
    )
    data_inizio = models.DateField(db_column="DATA_INIZIO", blank=True, null=True)
    data_fine = models.DateField(db_column="DATA_FINE", blank=True, null=True)
    dt_mod = models.DateField(db_column="DT_MOD", blank=True, null=True)
    id_user_mod = models.ForeignKey(
        get_user_model(),
        on_delete=models.SET_NULL,
        db_column="id_user_mod",
        blank=True,
        null=True,
        related_name="+",
    )

    class Meta:
        managed = False
        db_table = "LABORATORIO_COMITATO_GESTIONE"

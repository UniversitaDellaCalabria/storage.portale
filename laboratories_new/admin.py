from django.contrib import admin
from django.utils import timezone

from .models import (
    LaboratorioAnagraficaProgetto,
    LaboratorioContestoFondo,
    LaboratorioFondo,
    LaboratorioRuolo,
    LaboratorioTipoAccreditamento,
    LaboratorioTipoManutenzione,
    LaboratorioTipoProgetto,
    LaboratorioTipoRischio,
)


class _CatalogAdmin(admin.ModelAdmin):
    """
    Cataloghi usati nella gestione dei laboratori (tipi di progetto, fondi,
    tipi di manutenzione/accreditamento/rischio): si compilano da qui.
    """

    exclude = ("dt_mod", "id_user_mod")

    def save_model(self, request, obj, form, change):
        obj.dt_mod = timezone.localdate()
        obj.id_user_mod = request.user
        super().save_model(request, obj, form, change)


@admin.register(LaboratorioContestoFondo)
class LaboratorioContestoFondoAdmin(_CatalogAdmin):
    list_display = ("descrizione_it", "descrizione_en")
    search_fields = ("descrizione_it", "descrizione_en")


@admin.register(LaboratorioFondo)
class LaboratorioFondoAdmin(_CatalogAdmin):
    list_display = ("nome_fondo_it", "nome_fondo_en", "laboratorio_contesto_fondo")
    list_filter = ("laboratorio_contesto_fondo",)
    search_fields = ("nome_fondo_it", "nome_fondo_en")


@admin.register(LaboratorioRuolo)
class LaboratorioRuoloAdmin(_CatalogAdmin):
    list_display = ("descr_ruolo_it", "descr_ruolo_en")
    search_fields = ("descr_ruolo_it", "descr_ruolo_en")


@admin.register(LaboratorioTipoProgetto)
class LaboratorioTipoProgettoAdmin(_CatalogAdmin):
    list_display = ("descrizione_it", "descrizione_en")
    search_fields = ("descrizione_it", "descrizione_en")


@admin.register(LaboratorioAnagraficaProgetto)
class LaboratorioAnagraficaProgettoAdmin(_CatalogAdmin):
    list_display = ("nome_progetto", "cup", "tipo_progetto", "laboratorio_fondo")
    list_filter = ("tipo_progetto", "laboratorio_fondo")
    search_fields = ("nome_progetto", "cup")


@admin.register(LaboratorioTipoManutenzione)
class LaboratorioTipoManutenzioneAdmin(_CatalogAdmin):
    list_display = ("tipo", "descrizione_it")
    search_fields = ("tipo", "descrizione_it", "descrizione_en")


@admin.register(LaboratorioTipoAccreditamento)
class LaboratorioTipoAccreditamentoAdmin(_CatalogAdmin):
    list_display = ("tipo", "ente", "descrizione_it")
    search_fields = ("tipo", "ente", "descrizione_it")


@admin.register(LaboratorioTipoRischio)
class LaboratorioTipoRischioAdmin(_CatalogAdmin):
    list_display = ("tipo_rischio_it", "tipo_rischio_en")
    search_fields = ("tipo_rischio_it", "tipo_rischio_en")

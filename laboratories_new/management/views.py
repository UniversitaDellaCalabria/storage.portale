import datetime
import logging

from addressbook.models import Personale
from addressbook.utils import get_personale_matricola
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.admin.utils import _get_changed_field_labels_from_form
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.db.models import Prefetch, Q
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.utils.translation import gettext_lazy as _
from generics.forms import ChoosenPersonForm
from generics.utils import custom_message, log_action
from .utils import (
    LOG_REQUESTED_APPROVAL,
    LOG_APPROVED,
    PERSONALE_BROKEN_DATE_FIELDS,
    approval_requested,
    laboratory_status,
)
from laboratories_new.models import (
    LaboratorioAffiliati,
    LaboratorioAnagraficaAttrezzature,
    LaboratorioAttrezzaturaProgetto,
    LaboratorioAttrezzature,
    LaboratorioAttrezzatureManutenzioni,
    LaboratorioAttrezzatureRischi,
    LaboratorioComitatoGestione,
    LaboratorioDatiErc1,
    LaboratorioDipartimenti,
    LaboratorioResponsabile,
    LaboratorioRuolo,
    LaboratorioServizi,
    LaboratorioServiziAccreditamento,
    LaboratorioSnapshot,
    LaboratorioUbicazione,
)
from laboratories_new.settings import (
    OFFICE_LABORATORIES,
    OFFICE_LABORATORY_VALIDATORS,
    TO_VALIDATORS_EMAIL_MESSAGE,
    TO_VALIDATORS_EMAIL_SUBJECT,
)
from laboratories_new.snapshot_diff import (
    laboratory_pending_changes,
    published_role_holder,
    published_section_labels,
    row_pending_change,
)
from laboratories_new.snapshot_service import (
    current_snapshots,
    delete_logo_on_commit,
    published_logo_names,
    refresh_snapshot,
)
from organizational_area.models import OrganizationalStructureOfficeEmployee
from research_lines.models import RicercaErc1
from structures.models import DidatticaDipartimento

from .decorators import (
    can_edit_laboratories,
    can_manage_laboratories,
    can_view_laboratories,
    check_if_superuser,
)
from .forms import (
    LaboratorioAffiliatiForm,
    LaboratorioAltriDipartimentiForm,
    LaboratorioAnagraficaAttrezzatureForm,
    LaboratorioAttrezzaturaProgettoForm,
    LaboratorioNuovoProgettoForm,
    LaboratorioAttrezzatureForm,
    LaboratorioAffiliatoForm,
    LaboratorioAttrezzatureManutenzioniForm,
    LaboratorioComitatoGestioneForm,
    LaboratorioComitatoGestioneNewForm,
    LaboratorioDatiBaseForm,
    LaboratorioDatiBaseScientificDirectorChoosenPersonForm,
    LaboratorioDatiErc1Form,
    LaboratorioDipartimentiForm,
    LaboratorioPersonaleForm,
    LaboratorioServiziAccreditamentoForm,
    LaboratorioServiziForm,
    LaboratorioUbicazioneForm,
)
from .utils import (
    MANAGEMENT_ROLES,
    NON_AFFILIATE_ROLES,
    ROLE_RESEARCHER,
    ROLE_SAFETY_MANAGER,
    ROLE_SCIENTIFIC_DIRECTOR,
    ROLE_TECHNICIAN,
    COMMITTEE_SIZE,
    _get_allowed_department_codes,
    _get_user_roles,
    _is_user_scientific_director,
    _not_ended,
    _still_valid,
    committee_errors,
    edit_laboratory,
    is_still_valid,
    scientific_director_conflict,
    scientific_director_conflict_message,
)

logger = logging.getLogger(__name__)


def _show_form_errors(request, *forms):
    for f in forms:
        for k, v in f.errors.items():
            field = f.fields.get(k)
            label = field.label if field else _("Error")
            messages.add_message(request, messages.ERROR, f"<b>{label}</b>: {v}")


_PERSONALE_DEFER = tuple(
    "matricola_personale__" + f for f in PERSONALE_BROKEN_DATE_FIELDS
)


def _personale_qs():
    """
    Personale con i soli campi che servono qui.
    DT_INS/DT_MOD della tabella PERSONALE sono DATE, mentre il modello
    (InsModAbstract) li dichiara DateTimeField: caricarli fa fallire la
    conversione del backend MySQL ('datetime.date' has no attribute 'utcoffset').
    """
    return Personale.objects.only("matricola", "id_ab", "nome", "cognome")


def _redirect_to_laboratory(laboratory_id):
    return redirect(
        "laboratories_new:management:laboratory-edit", laboratory_id=laboratory_id
    )


def _can_write(request, laboratory, my_offices):
    return (
        request.user.is_superuser
        or (my_offices is not None and my_offices.exists())
        or _is_user_scientific_director(request, laboratory)
    )


@login_required
@can_manage_laboratories
def laboratories(request, laboratory=None, my_offices=None, is_validator=False):
    """
    lista dei laboratori
    """
    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        "#": _("Laboratories"),
    }
    context = {
        "breadcrumbs": breadcrumbs,
        # manage=1: solo i laboratori gestibili dall'utente (vedi LaboratoryAccessMixin)
        "url": f'{reverse("laboratories_new:apiv2_new:laboratories-list")}?manage=1',
    }
    return render(request, "laboratories_new/laboratories.html", context)


def _current_role_holder(laboratory, role_descr):
    """Responsabile in corso per un ruolo: interno (Responsabile) o esterno (Affiliati)."""
    today = datetime.date.today()
    still_valid = _still_valid(today)

    internal = (
        LaboratorioResponsabile.objects.filter(
            still_valid,
            laboratorio_dati_base=laboratory,
            laboratorio_ruolo__descr_ruolo_it=role_descr,
        )
        .select_related("matricola_personale")
        .defer(*_PERSONALE_DEFER)
        .order_by("-data_inizio", "-id")
        .first()
    )
    if internal and internal.matricola_personale:
        p = internal.matricola_personale
        return {"label": f"{p.cognome} {p.nome}", "external": False}

    external = (
        LaboratorioAffiliati.objects.filter(
            still_valid,
            laboratorio_dati_base=laboratory,
            laboratorio_ruolo__descr_ruolo_it=role_descr,
        )
        .order_by("-data_inizio", "-id")
        .first()
    )
    if external:
        return {"label": external.nome_cognome, "external": True}
    return None


def _already_has_role(laboratory, role_descr, person_form):
    """
    True se la persona del form (interna o esterna) ha gia' questo ruolo in
    corso nel laboratorio. Una persona puo' avere piu' ruoli diversi (e stare
    in piu' laboratori), ma non due volte lo stesso ruolo nello stesso laboratorio.
    """
    rows = LaboratorioAffiliati.objects.filter(
        _not_ended(),
        laboratorio_dati_base=laboratory,
        laboratorio_ruolo__descr_ruolo_it__iexact=role_descr,
    )
    code = person_form.cleaned_data.get("choosen_person")
    if code:
        rows = rows.filter(matricola_personale__matricola=get_personale_matricola(code))
    else:
        name = (person_form.cleaned_data.get("laboratory_staff") or "").strip()
        rows = rows.filter(matricola_personale__isnull=True, nome_cognome__iexact=name)
    return rows.exists()


_ALREADY_HAS_ROLE = _("This person already has this role in the laboratory")

# organi di gestione: etichette mostrate nelle pagine
MANAGEMENT_ROLE_LABELS = {
    "technical-manager": _("Technical Manager"),
    "safety-officer": _("Safety Officer"),
    "safety-manager": _("Safety Manager"),
}


def _close_current_role_holders(request, laboratory, role, today):
    """Chiude i titolari in corso di un ruolo (interni ed esterni)."""
    still_valid = _not_ended(today)
    closed = LaboratorioResponsabile.objects.filter(
        still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
    ).update(data_fine=today, dt_mod=today, id_user_mod=request.user)
    closed += LaboratorioAffiliati.objects.filter(
        still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
    ).update(data_fine=today, dt_mod=today, id_user_mod=request.user)
    return closed


def _get_or_create_role(request, descr_it, descr_en=None, today=None):
    today = today or datetime.date.today()
    role = LaboratorioRuolo.objects.filter(descr_ruolo_it=descr_it).first()
    if role is None:
        role = LaboratorioRuolo.objects.create(
            descr_ruolo_it=descr_it,
            descr_ruolo_en=descr_en,
            dt_mod=today,
            id_user_mod=request.user,
        )
    return role


# form da cui prendere le etichette dei campi di ogni sezione
_SECTION_FORMS = {
    "departments": LaboratorioDipartimentiForm,
    "locations": LaboratorioUbicazioneForm,
    "services": LaboratorioServiziForm,
    "affiliates": LaboratorioAffiliatiForm,
    "committee": LaboratorioComitatoGestioneForm,
    # un'attrezzatura e' assegnazione + scheda: due form
    "equipment": (LaboratorioAttrezzatureForm, LaboratorioAnagraficaAttrezzatureForm),
}


def _field_label(section, name):
    form_classes = _SECTION_FORMS.get(section) or ()
    if not isinstance(form_classes, tuple):
        form_classes = (form_classes,)
    for form_cls in form_classes:
        field = form_cls.base_fields.get(name)
        if field is not None and field.label:
            return field.label
    if section == "researches_erc1" and name == "ricerca_erc1":
        return _("ERC Classification")
    nested_labels = {
        "progetti": _("Projects"),
        "manutenzioni": _("Maintenance"),
        "accreditamenti": _("Accreditations"),
    }
    if name in nested_labels:
        return nested_labels[name]
    return name.replace("_", " ").capitalize()


def _field_changes_list(section, fields):
    """[{label, published}] dai campi modificati di una riga, per il template."""
    return [
        {"label": _field_label(section, name), "published": value}
        for name, value in fields.items()
    ]


def _pending_snapshot(laboratory):
    """
    Dati dello snapshot in corso se il laboratorio ha modifiche in attesa
    (pubblicato e non approvato), altrimenti None: senza versione pubblicata
    o senza modifiche non c'e' niente da confrontare.
    """
    if laboratory.visibile:
        return None
    return current_snapshots([laboratory.pk]).get(laboratory.pk)


def _annotate_form_with_row(form, laboratory, section, obj, extra_forms=()):
    """
    Confronta la riga `obj` con quella pubblicata e annota i campi del form
    (e di extra_forms) modificati (field.pending_change). Ritorna lo stato
    della riga per il template: None, {"state": "added"} o {"state": "changed", ...}.
    """
    data = _pending_snapshot(laboratory)
    if data is None:
        return None
    # riletta dal DB: dopo un POST non valido l'istanza del form contiene i
    # valori inviati, non quelli salvati
    obj = type(obj).objects.filter(pk=obj.pk).first()
    if obj is None:
        return None
    change = row_pending_change(data, section, obj)
    if change and change["state"] == "changed":
        for name, value in change["fields"].items():
            for f in (form, *extra_forms):
                if name in f.fields:
                    f.fields[name].pending_change = {"published": value}
    return change


def _pending_erc1(laboratory):
    """Classificazione ERC pubblicata, se diversa da quella attuale."""
    data = _pending_snapshot(laboratory)
    if data is None:
        return None
    published = published_section_labels(data, "researches_erc1")
    current = list(
        LaboratorioDatiErc1.objects.filter(laboratorio_dati_base=laboratory)
        .values_list("ricerca_erc1__descrizione", flat=True)
    )
    norm = lambda items: sorted(i or "-" for i in items)  # noqa: E731
    if norm(published) == norm(current):
        return None
    return {"label": _("ERC Classification"), "items": sorted(published)}


def _holder_change(current, published):
    """Titolare pubblicato di un ruolo, se diverso da quello attuale."""
    cur = current["label"] if current else None
    pub = published["label"] if published else None
    if cur == pub:
        return None
    return {"published": published}


def _pending_holder(laboratory, role_descr):
    data = _pending_snapshot(laboratory)
    if data is None:
        return None
    return _holder_change(
        _current_role_holder(laboratory, role_descr),
        published_role_holder(data, role_descr),
    )


def _pending_changes(
    laboratory,
    snapshot_data,
    *,
    form,
    departments,
    researches_erc1,
    locations,
    services,
    affiliates,
    equipment,
    committee,
    scientific_director,
    management_roles,
):
    """
    Confronta tabelle e snapshot in corso e annota cio' che va mostrato:

    - sui campi del form: field.pending_change = {"published": valore pubblicato}
    - sulle righe (oggetti o dict): pending_state ("added" | "changed") e, per
      quelle modificate, published (la riga com'e' pubblicata)
    - le righe tolte ma ancora pubblicate tornano in pending[<sezione>_removed]
    """
    erc1_objs = LaboratorioDatiErc1.objects.filter(laboratorio_dati_base=laboratory)
    # riletto dal DB: dopo un POST non valido il form ha gia' scritto i valori
    # inviati nell'istanza, che non sono quelli salvati
    saved = type(laboratory).objects.get(pk=laboratory.pk)
    diff = laboratory_pending_changes(
        saved,
        snapshot_data,
        {
            "departments": departments,
            "researches_erc1": erc1_objs,
            "locations": locations,
            "services": services,
            "affiliates": affiliates,
            "equipment": equipment,
            "committee": committee,
        },
    )

    # campi dell'anagrafica
    for name, change in diff["fields"].items():
        if name == "nome_file_logo" and change["published"]:
            storage = laboratory._meta.get_field("nome_file_logo").storage
            change["url"] = storage.url(change["published"])
        if name in form.fields:
            form.fields[name].pending_change = change

    def _mark(items, section, get_id, set_attr):
        d = diff[section]
        for item in items:
            item_id = get_id(item)
            if item_id in d["added"]:
                set_attr(item, "pending_state", "added")
            elif item_id in d["changed"]:
                published = d["changed"][item_id]
                set_attr(item, "pending_state", "changed")
                set_attr(item, "published", published)
                set_attr(
                    item,
                    "pending_fields",
                    _field_changes_list(section, published.get("fields", {})),
                )

    def _obj_set(item, key, value):
        setattr(item, key, value)

    def _dict_set(item, key, value):
        item[key] = value

    _mark(departments, "departments", lambda o: o.pk, _obj_set)
    _mark(locations, "locations", lambda o: o.pk, _obj_set)
    _mark(services, "services", lambda o: o.pk, _obj_set)
    _mark(affiliates, "affiliates", lambda o: o.pk, _obj_set)
    _mark(equipment, "equipment", lambda o: o.pk, _obj_set)
    _mark(committee, "committee", lambda o: o.pk, _obj_set)
    _mark(researches_erc1, "researches_erc1", lambda r: r["id"], _dict_set)

    # personale tolto: diviso come nella pagina (ricercatori / tecnici); i
    # titolari dei ruoli (organi di gestione) si confrontano a parte
    removed_staff = diff["affiliates"]["removed"]
    research_staff_removed = [
        r for r in removed_staff if r["ruolo"] == ROLE_RESEARCHER[0]
    ]
    technicians_removed = [
        r for r in removed_staff if r["ruolo"] == ROLE_TECHNICIAN[0]
    ]
    affiliates_removed = [
        {**r, "detail": r["ruolo"]} for r in removed_staff if _is_affiliate(r["ruolo"])
    ]

    # i campi che il form non mostra (es. dipartimenti) sono gia' nelle sezioni
    shown_fields = {n for n in diff["fields"] if n in form.fields}
    return {
        "has_changes": diff["has_changes"],
        "fields": shown_fields,
        "departments_removed": diff["departments"]["removed"],
        "researches_erc1_removed": diff["researches_erc1"]["removed"],
        "locations_removed": diff["locations"]["removed"],
        "services_removed": diff["services"]["removed"],
        "equipment_removed": diff["equipment"]["removed"],
        "committee_removed": diff["committee"]["removed"],
        "research_staff_removed": research_staff_removed,
        "technicians_removed": technicians_removed,
        "affiliates_removed": affiliates_removed,
        "scientific_director": _holder_change(
            scientific_director, diff["scientific_director"]
        ),
        "management_roles": {
            key: _holder_change(
                management_roles[key], diff["management_roles"].get(key)
            )
            for key in MANAGEMENT_ROLES
        },
    }


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    user_lab_offices = OrganizationalStructureOfficeEmployee.objects.filter(
        employee=request.user,
        office__is_active=True,
        office__organizational_structure__is_active=True,
        office__name=OFFICE_LABORATORIES,
    )
    # None per il superuser (nessuna restrizione), altrimenti i codici dei suoi uffici
    allowed_related_departments_codes = _get_allowed_department_codes(
        request, user_lab_offices
    )

    lab_departments = LaboratorioDipartimenti.objects.filter(
        laboratorio_dati_base=laboratory
    ).select_related("didattica_dipartimento")

    initial = {
        "choosen_department_id": list(
            lab_departments.values_list("didattica_dipartimento_id", flat=True)
        )
    }

    form = LaboratorioDatiBaseForm(
        initial=initial,
        allowed_department_codes=allowed_related_departments_codes,
        instance=laboratory,
    )

    # LaboratorioDatiErc1
    researches_erc1 = LaboratorioDatiErc1.objects.filter(
        laboratorio_dati_base=laboratory_id
    ).values("id", "ricerca_erc1", "ricerca_erc1__descrizione")
    # LaboratorioUbicazione
    locations = LaboratorioUbicazione.objects.filter(
        laboratorio_dati_base=laboratory_id
    ).select_related("anagrafica_ubicazione")
    # LaboratorioServizi
    services = (
        LaboratorioServizi.objects.filter(laboratorio_dati_base=laboratory_id)
        .select_related("laboratorio_anagrafica_servizi", "traiettoria_s3")
        .prefetch_related(
            Prefetch(
                "accreditamenti",
                queryset=LaboratorioServiziAccreditamento.objects.select_related(
                    "tipo_accreditamento"
                ).order_by("data_scadenza", "id"),
            )
        )
    )
    # LaboratorioComitatoGestione
    committee = (
        LaboratorioComitatoGestione.objects.filter(laboratorio_dati_base=laboratory_id)
        .select_related("matricola_personale")
        .defer(*_PERSONALE_DEFER)
        .order_by("matricola_personale__cognome", "matricola_personale__nome", "id")
    )
    # LaboratorioAffiliati
    affiliates = LaboratorioAffiliati.objects.filter(
        laboratorio_dati_base=laboratory_id
    ).select_related("matricola_personale", "laboratorio_ruolo").defer(*_PERSONALE_DEFER)
    # LaboratorioAttrezzature
    equipment = (
        LaboratorioAttrezzature.objects.filter(laboratorio_dati_base=laboratory_id)
        .select_related(
            "anagrafica_attrezzature__laboratorio_responsabile",
            "anagrafica_ubicazione",
        )
        .prefetch_related(
            "rischi__tipo_rischio",
            Prefetch(
                "anagrafica_attrezzature__progetti",
                queryset=LaboratorioAttrezzaturaProgetto.objects.select_related(
                    "anagrafica_progetto__tipo_progetto",
                    "anagrafica_progetto__laboratorio_fondo__laboratorio_contesto_fondo",
                ).order_by("id"),
            ),
            Prefetch(
                "anagrafica_attrezzature__manutenzioni",
                queryset=LaboratorioAttrezzatureManutenzioni.objects.select_related(
                    "tipo_manutenzione"
                ).order_by("-data_prevista", "-id"),
            ),
        )
        .order_by("anagrafica_attrezzature__descrizione_it", "id")
    )

    def _with_role(role):
        return [
            a
            for a in affiliates
            if a.laboratorio_ruolo and a.laboratorio_ruolo.descr_ruolo_it == role[0]
        ]

    research_staff = _with_role(ROLE_RESEARCHER)
    technicians = _with_role(ROLE_TECHNICIAN)
    affiliate_members = [
        a
        for a in affiliates
        if _is_affiliate(a.laboratorio_ruolo.descr_ruolo_it if a.laboratorio_ruolo else None)
    ]

    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))

        form = LaboratorioDatiBaseForm(
            data=request.POST,
            files=request.FILES,
            allowed_department_codes=allowed_related_departments_codes,
            instance=laboratory,
        )

        if form.is_valid():
            # salva le modifiche e rende il laboratorio "non visibile"; lo snapshot
            # (versione pubblicata) resta quello dell'ultima approvazione
            with edit_laboratory(request, laboratory):
                laboratory = form.save(commit=False)
                laboratory.save()

                _sync_laboratory_departments(request, form, laboratory)

            if form.changed_data:
                changed_field_labels = _get_changed_field_labels_from_form(
                    form, form.changed_data
                )
                log_action(
                    user=request.user,
                    obj=laboratory,
                    flag=CHANGE,
                    msg=[{"changed": {"fields": changed_field_labels}}],
                )

            messages.add_message(
                request, messages.SUCCESS, _("Laboratory edited successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    logs = LogEntry.objects.filter(
        content_type_id=ContentType.objects.get_for_model(laboratory).pk,
        object_id=laboratory.pk,
    )

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        "#": laboratory.nome_laboratorio,
    }
    user_roles = _get_user_roles(request, laboratory, my_offices, is_validator)

    snapshot_data = current_snapshots([laboratory.pk]).get(laboratory.pk)
    departments = list(lab_departments)
    researches_erc1 = list(researches_erc1)
    locations = list(locations)
    services = list(services)
    committee = list(committee)
    affiliates = list(affiliates)
    equipment = list(equipment)
    scientific_director = _current_role_holder(laboratory, ROLE_SCIENTIFIC_DIRECTOR[0])
    # organi di gestione: {chiave: titolare in corso}
    management_holders = {
        key: _current_role_holder(laboratory, role[0])
        for key, role in MANAGEMENT_ROLES.items()
    }

    pending = None
    # modifiche in attesa su un laboratorio gia' pubblicato: si confrontano le
    # tabelle con lo snapshot per mostrare valore pubblicato e modifica in corso
    if snapshot_data is not None and not laboratory.visibile:
        pending = _pending_changes(
            laboratory,
            snapshot_data,
            form=form,
            departments=departments,
            researches_erc1=researches_erc1,
            locations=locations,
            services=services,
            affiliates=affiliates,
            equipment=equipment,
            committee=committee,
            scientific_director=scientific_director,
            management_roles=management_holders,
        )

    return render(
        request,
        "laboratories_new/laboratory.html",
        {
            "breadcrumbs": breadcrumbs,
            "logs": logs,
            "form": form,
            "laboratory": laboratory,
            "departments": departments,
            "researches_erc1": researches_erc1,
            "locations": locations,
            "services": services,
            "scientific_director": scientific_director,
            "management_roles": [
                {
                    "key": key,
                    "label": MANAGEMENT_ROLE_LABELS[key],
                    "holder": management_holders[key],
                    "pending": (
                        pending["management_roles"].get(key) if pending else None
                    ),
                }
                for key in MANAGEMENT_ROLES
            ],
            "research_staff": research_staff,
            "technicians": technicians,
            "affiliate_members": affiliate_members,
            "equipment": equipment,
            "committee": committee,
            "committee_size": COMMITTEE_SIZE,
            # membri in corso oggi: devono essere COMMITTEE_SIZE
            "committee_active": sum(1 for m in committee if is_still_valid(m)),
            "today": datetime.date.today(),
            "status": laboratory_status(laboratory),
            "approval_requested": approval_requested(laboratory),
            # ha uno snapshot in corso, cioe' una versione visibile all'esterno
            "published": snapshot_data is not None,
            # differenze tra versione pubblicata e modifiche in attesa (o None)
            "pending": pending,
            "user_roles": user_roles,
            "can_edit": user_roles["superuser"] or user_roles["operator"],
            # il validatore approva direttamente: non richiede l'approvazione
            "can_request_approval": (
                user_roles["superuser"] or user_roles["operator"]
            ) and not user_roles["validator"],
        },
    )


def _sync_laboratory_departments(request, form, laboratory):
    """
    Allinea LaboratorioDipartimenti ai dipartimenti scelti nel form.
    Rimuove solo quelli deselezionati che l'operatore poteva effettivamente
    vedere/scegliere (così non tocca dipartimenti fuori dal suo perimetro).
    """
    selected_ids = {int(i) for i in form.cleaned_data["choosen_department_id"]}
    # NB: non usare le choices del campo: includono anche i dipartimenti gia'
    # associati fuori dal perimetro dell'operatore (mostrati ma non gestibili)
    editable_ids = form.editable_department_ids

    current = LaboratorioDipartimenti.objects.filter(laboratorio_dati_base=laboratory)

    # Rimozione dei deselezionati (solo nel perimetro dell'operatore)
    current.filter(didattica_dipartimento_id__in=editable_ids - selected_ids).delete()

    existing_ids = set(current.values_list("didattica_dipartimento_id", flat=True))
    has_main = current.filter(principale=True).exists()

    # Aggiunta dei nuovi (solo nel perimetro dell'operatore)
    new_departments = DidatticaDipartimento.objects.filter(
        pk__in=(selected_ids - existing_ids) & editable_ids
    )
    for department in new_departments:
        LaboratorioDipartimenti.objects.create(
            laboratorio_dati_base=laboratory,
            didattica_dipartimento=department,
            descr_dip_lab=department.dip_des_it,
            principale=not has_main,
            data_inizio=datetime.date.today(),
            dt_mod=datetime.date.today(),
            id_user_mod=request.user,
        )
        has_main = True

    # Se e' stato rimosso il principale e ne restano altri, ne promuovo uno
    if not has_main:
        first = current.order_by("id").first()
        if first:
            first.principale = True
            first.save(update_fields=["principale"])


@login_required
@can_manage_laboratories
def laboratory_new(request, laboratory=None, my_offices=None, is_validator=False):
    if not (
        request.user.is_superuser or (my_offices is not None and my_offices.exists())
    ):
        return custom_message(request, _("Permission denied"))

    # None per il superuser (nessuna restrizione), altrimenti i codici dei suoi uffici
    allowed_related_departments_codes = _get_allowed_department_codes(
        request, my_offices
    )

    form = LaboratorioDatiBaseForm(
        allowed_department_codes=allowed_related_departments_codes
    )

    # il responsabile scientifico e' sempre una persona interna (rubrica)
    scientific_director_form = LaboratorioDatiBaseScientificDirectorChoosenPersonForm(
        required=True
    )
    person = None

    if request.POST:
        form = LaboratorioDatiBaseForm(
            data=request.POST,
            files=request.FILES,
            allowed_department_codes=allowed_related_departments_codes,
        )
        scientific_director_form = (
            LaboratorioDatiBaseScientificDirectorChoosenPersonForm(
                data=request.POST, required=True
            )
        )
        if scientific_director_form.is_valid():
            # il selettore invia l'alias email (es. "mario.rossi") oppure
            # l'id_ab: get_personale_matricola gestisce entrambi i casi
            person = get_object_or_404(
                _personale_qs(),
                matricola=get_personale_matricola(
                    scientific_director_form.cleaned_data["choosen_scientific_director"]
                ),
            )
            other = scientific_director_conflict(person)
            if other is not None:
                scientific_director_form.add_error(
                    "choosen_scientific_director",
                    scientific_director_conflict_message(person, other),
                )

        if form.is_valid() and scientific_director_form.is_valid():
            today = datetime.date.today()

            with transaction.atomic():
                laboratory = form.save(commit=False)
                laboratory.user_mod = request.user
                laboratory.dt_mod = timezone.now()
                laboratory.visibile = False
                laboratory.save()

                # Dipartimenti: il primo scelto è quello principale
                department_ids = [
                    int(i) for i in form.cleaned_data["choosen_department_id"]
                ]
                departments = {
                    d.pk: d
                    for d in DidatticaDipartimento.objects.filter(pk__in=department_ids)
                }
                is_first = True
                for department_id in department_ids:
                    department = departments.get(department_id)
                    if department is None:
                        continue
                    LaboratorioDipartimenti.objects.create(
                        laboratorio_dati_base=laboratory,
                        didattica_dipartimento=department,
                        descr_dip_lab=department.dip_des_it,
                        principale=is_first,
                        data_inizio=today,
                        dt_mod=today,
                        id_user_mod=request.user,
                    )
                    is_first = False

                # Ruoli (responsabile scientifico e preposto sicurezza)
                roles = [
                    _get_or_create_role(request, descr_it, descr_en, today)
                    for descr_it, descr_en in (
                        ROLE_SCIENTIFIC_DIRECTOR,
                        ROLE_SAFETY_MANAGER,
                    )
                ]

                # responsabile scientifico (e, all'inizio, anche preposto alla
                # sicurezza): persona interna -> LaboratorioResponsabile
                for role in roles:
                    LaboratorioResponsabile.objects.create(
                        laboratorio_dati_base=laboratory,
                        matricola_personale=person,
                        laboratorio_ruolo=role,
                        data_inizio=today,
                        dt_mod=today,
                        id_user_mod=request.user,
                    )
                # nessuno snapshot: il laboratorio sara' pubblicato all'approvazione

            log_action(
                user=request.user, obj=laboratory, flag=ADDITION, msg=[{"added": {}}]
            )

            messages.add_message(
                request,
                messages.SUCCESS,
                _(
                    "Laboratory anagraphic created successfully, please fill in the other fields"
                ),
            )
            return _redirect_to_laboratory(laboratory.pk)
        else:  # pragma: no cover
            _show_form_errors(request, form, scientific_director_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        "#": _("New"),
    }
    return render(
        request,
        "laboratories_new/laboratory_new.html",
        {
            "breadcrumbs": breadcrumbs,
            "url": reverse("teachers:apiv1:teachers-list"),
            "form": form,
            "departments_api": reverse("structures:apiv1:departments-list"),
            "teachers_api": reverse("teachers:apiv1:teachers-list"),
            "scientific_director_label": "choosen_scientific_director",
            "scientific_director_form": scientific_director_form,
            "choosen_scientific_director": (
                f"{person.cognome} {person.nome}" if person else None
            ),
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_scientific_director_edit(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    today = datetime.date.today()

    # Ruolo "responsabile scientifico"
    role = LaboratorioRuolo.objects.filter(
        descr_ruolo_it=ROLE_SCIENTIFIC_DIRECTOR[0]
    ).first()

    # Record attualmente in corso (gia iniziati e non ancora chiusi)
    still_valid = _still_valid(today)

    current_internal = None
    current_external = None
    if role:
        current_internal = (
            LaboratorioResponsabile.objects.filter(
                still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
            )
            .select_related("matricola_personale")
            .defer(*_PERSONALE_DEFER)
            .order_by("-data_inizio", "-id")
            .first()
        )
        current_external = (
            LaboratorioAffiliati.objects.filter(
                still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
            )
            .order_by("-data_inizio", "-id")
            .first()
        )

    old_label = None
    initial = {}
    if current_internal and current_internal.matricola_personale:
        scientific_director = current_internal.matricola_personale
        old_label = f"{scientific_director.cognome} {scientific_director.nome}"
        initial = {"choosen_person": scientific_director.id_ab}
    elif current_external:
        # responsabile esterno inserito prima che fossero ammessi solo interni:
        # resta finche' non viene sostituito da una persona interna
        old_label = current_external.nome_cognome

    # il responsabile scientifico e' sempre una persona interna (rubrica)
    form = ChoosenPersonForm(initial=initial, required=True)

    if request.POST:
        form = ChoosenPersonForm(data=request.POST, required=True)
        scientific_director = None
        if form.is_valid():
            scientific_director = get_object_or_404(
                _personale_qs(),
                matricola=get_personale_matricola(form.cleaned_data["choosen_person"]),
            )
            other = scientific_director_conflict(scientific_director, laboratory)
            if other is not None:
                form.add_error(
                    "choosen_person",
                    scientific_director_conflict_message(scientific_director, other),
                )

        if form.is_valid():
            new_label = f"{scientific_director.cognome} {scientific_director.nome}"
            with edit_laboratory(request, laboratory):
                role = _get_or_create_role(
                    request,
                    ROLE_SCIENTIFIC_DIRECTOR[0],
                    ROLE_SCIENTIFIC_DIRECTOR[1],
                    today,
                )

                # Chiudo i responsabili scientifici in corso (anche esterni)
                _close_current_role_holders(request, laboratory, role, today)

                # Creo il nuovo responsabile scientifico
                LaboratorioResponsabile.objects.create(
                    laboratorio_dati_base=laboratory,
                    matricola_personale=scientific_director,
                    laboratorio_ruolo=role,
                    data_inizio=today,
                    dt_mod=today,
                    id_user_mod=request.user,
                )

            if old_label != new_label:
                log_action(
                    user=request.user,
                    obj=laboratory,
                    flag=CHANGE,
                    msg=f"Sostituito responsabile scientifico {old_label} con {new_label}",
                )

            messages.add_message(
                request,
                messages.SUCCESS,
                _("Laboratory scientific director edited successfully"),
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-scientific-director-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): _("Scientific Director"),
    }

    return render(
        request,
        "laboratories_new/laboratory_choose_internal_person.html",
        {
            "breadcrumbs": breadcrumbs,
            "laboratory": laboratory,
            "choosen_person": old_label,
            "form": form,
            "item_label": _("Scientific Director"),
            "edit": 1,
            "pending_holder": _pending_holder(laboratory, ROLE_SCIENTIFIC_DIRECTOR[0]),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
            "url": reverse("teachers:apiv1:teachers-list"),
            "including": "blocks/crud_teacherslist.html",
        },
    )


def _management_role(role_key):
    """Ruolo degli organi di gestione dalla chiave nell'URL (404 se non esiste)."""
    role = MANAGEMENT_ROLES.get(role_key)
    if role is None:
        raise Http404
    return role


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_management_role_edit(
    request,
    laboratory_id,
    role_key,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    """
    Organi di gestione (responsabile tecnico, addetto e preposto alla
    sicurezza): una sola persona interna per ruolo. La nuova persona sostituisce
    quella in corso, che viene chiusa con data fine oggi.
    """
    role_descr = _management_role(role_key)
    item_label = MANAGEMENT_ROLE_LABELS[role_key]
    today = datetime.date.today()

    role = LaboratorioRuolo.objects.filter(descr_ruolo_it=role_descr[0]).first()

    # Record attualmente in corso (gia iniziati e non ancora chiusi)
    still_valid = _still_valid(today)

    current_internal = None
    current_external = None
    if role:
        current_internal = (
            LaboratorioResponsabile.objects.filter(
                still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
            )
            .select_related("matricola_personale")
            .defer(*_PERSONALE_DEFER)
            .order_by("-data_inizio", "-id")
            .first()
        )
        current_external = (
            LaboratorioAffiliati.objects.filter(
                still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
            )
            .order_by("-data_inizio", "-id")
            .first()
        )

    old_label = None
    initial = {}
    if current_internal and current_internal.matricola_personale:
        holder = current_internal.matricola_personale
        old_label = f"{holder.cognome} {holder.nome}"
        initial = {"choosen_person": holder.id_ab}
    elif current_external:
        # esterno inserito prima che fossero ammessi solo interni: resta
        # finche' non viene sostituito da una persona interna
        old_label = current_external.nome_cognome

    form = ChoosenPersonForm(initial=initial, required=True)

    if request.POST:
        form = ChoosenPersonForm(data=request.POST, required=True)

        if form.is_valid():
            holder = get_object_or_404(
                _personale_qs(),
                matricola=get_personale_matricola(form.cleaned_data["choosen_person"]),
            )
            new_label = f"{holder.cognome} {holder.nome}"

            with edit_laboratory(request, laboratory):
                role = _get_or_create_role(
                    request, role_descr[0], role_descr[1], today
                )

                # Chiudo i titolari in corso (anche esterni)
                _close_current_role_holders(request, laboratory, role, today)

                LaboratorioResponsabile.objects.create(
                    laboratorio_dati_base=laboratory,
                    matricola_personale=holder,
                    laboratorio_ruolo=role,
                    data_inizio=today,
                    dt_mod=today,
                    id_user_mod=request.user,
                )

            if old_label != new_label:
                log_action(
                    user=request.user,
                    obj=laboratory,
                    flag=CHANGE,
                    msg=f"Sostituito {role_descr[0].lower()} {old_label} con {new_label}",
                )

            messages.add_message(
                request,
                messages.SUCCESS,
                _("%(role)s edited successfully") % {"role": item_label},
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-management-role-edit",
            kwargs={"laboratory_id": laboratory_id, "role_key": role_key},
        ): item_label,
    }

    return render(
        request,
        "laboratories_new/laboratory_choose_internal_person.html",
        {
            "breadcrumbs": breadcrumbs,
            "laboratory": laboratory,
            "choosen_person": old_label,
            "form": form,
            "item_label": item_label,
            "edit": 1,
            "pending_holder": _pending_holder(laboratory, role_descr[0]),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
            "url": reverse("addressbook:apiv1:addressbook-list"),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_management_role_delete(
    request,
    laboratory_id,
    role_key,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    role_descr = _management_role(role_key)
    item_label = MANAGEMENT_ROLE_LABELS[role_key]
    today = datetime.date.today()
    still_valid = _not_ended(today)

    role = LaboratorioRuolo.objects.filter(descr_ruolo_it=role_descr[0]).first()

    # Controllo prima se c'e' qualcosa da chiudere: solo allora si apre la modifica
    # (e quindi lo snapshot) e il laboratorio torna "non visibile"
    has_current = bool(role) and (
        LaboratorioResponsabile.objects.filter(
            still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
        ).exists()
        or LaboratorioAffiliati.objects.filter(
            still_valid, laboratorio_dati_base=laboratory, laboratorio_ruolo=role
        ).exists()
    )

    if has_current:
        with edit_laboratory(request, laboratory):
            _close_current_role_holders(request, laboratory, role, today)

        log_action(
            user=request.user,
            obj=laboratory,
            flag=CHANGE,
            msg=f"Rimosso {role_descr[0].lower()}",
        )
        messages.add_message(
            request,
            messages.SUCCESS,
            _("%(role)s removed successfully") % {"role": item_label},
        )
    else:
        messages.add_message(
            request,
            messages.WARNING,
            _("No person to remove for %(role)s") % {"role": item_label},
        )

    return _redirect_to_laboratory(laboratory_id)


@login_required
@require_POST
@check_if_superuser
@can_manage_laboratories
def laboratory_delete(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    with transaction.atomic():
        # il logo pubblicato puo' essere diverso da quello attuale (modifica non
        # approvata): il signal post_delete cancella solo quello attuale
        for name in published_logo_names(laboratory.pk):
            delete_logo_on_commit(name)
        # LaboratorioSnapshot non ha FK verso il laboratorio: va ripulito a mano
        LaboratorioSnapshot.objects.filter(laboratorio_id=laboratory.pk).delete()
        # schede delle attrezzature: restano orfane dopo la cascata sulle
        # assegnazioni, si cancellano quelle non usate da altri laboratori
        item_ids = list(
            LaboratorioAttrezzature.objects.filter(
                laboratorio_dati_base=laboratory, anagrafica_attrezzature__isnull=False
            ).values_list("anagrafica_attrezzature_id", flat=True)
        )
        laboratory.delete()
        LaboratorioAnagraficaAttrezzature.objects.filter(
            pk__in=item_ids, assegnazioni__isnull=True
        ).delete()

    messages.add_message(
        request, messages.SUCCESS, _("Laboratory removed successfully")
    )
    return redirect("laboratories_new:management:laboratories")


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_extra_departments_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    department_form = LaboratorioAltriDipartimentiForm()
    if request.POST:
        department_form = LaboratorioAltriDipartimentiForm(data=request.POST)
        if department_form.is_valid() and department_form.cleaned_data.get(
            "choosen_department"
        ):
            today = datetime.date.today()
            department = get_object_or_404(
                DidatticaDipartimento,
                pk=department_form.cleaned_data["choosen_department"],
            )

            # Il dipartimento non deve essere già associato (principale o extra)
            already_associated = LaboratorioDipartimenti.objects.filter(
                _not_ended(today),
                laboratorio_dati_base=laboratory,
                didattica_dipartimento=department,
            ).exists()

            if already_associated:
                messages.add_message(
                    request,
                    messages.ERROR,
                    _(
                        "Extra departments must be different from the departments already associated with the Laboratory"
                    ),
                )
            else:
                with edit_laboratory(request, laboratory):
                    LaboratorioDipartimenti.objects.create(
                        laboratorio_dati_base=laboratory,
                        didattica_dipartimento=department,
                        descr_dip_lab=department.dip_des_it,
                        principale=False,
                        data_inizio=today,
                        dt_mod=today,
                        id_user_mod=request.user,
                    )

                log_action(
                    user=request.user,
                    obj=laboratory,
                    flag=ADDITION,
                    msg=_("Added extra department"),
                )

                messages.add_message(
                    request, messages.SUCCESS, _("Extra department added successfully")
                )
                return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, department_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-extra-departments-new",
            kwargs={"laboratory_id": laboratory_id},
        ): _("Extra Department"),
    }
    return render(
        request,
        "laboratories_new/laboratory_department.html",
        {
            "breadcrumbs": breadcrumbs,
            "form": department_form,
            "laboratory": laboratory,
            "choosen_department": None,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
            "url": reverse("structures:apiv1:departments-list"),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_extra_departments_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    # Solo dipartimenti extra di questo laboratorio (non il principale)
    extra_department_lab = get_object_or_404(
        LaboratorioDipartimenti,
        pk=data_id,
        laboratorio_dati_base=laboratory,
        principale=False,
    )

    with edit_laboratory(request, laboratory):
        extra_department_lab.delete()

    log_action(
        user=request.user,
        obj=laboratory,
        flag=CHANGE,
        msg=_("Deleted extra department"),
    )

    messages.add_message(
        request, messages.SUCCESS, _("Extra department removed successfully")
    )
    return _redirect_to_laboratory(laboratory_id)


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_researches_erc1_edit(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    # Previously selected researches
    researches_erc1_old = LaboratorioDatiErc1.objects.filter(
        laboratorio_dati_base=laboratory_id
    )

    # Ids to initialize form's checkboxes
    researches_erc1 = researches_erc1_old.values(
        "id",
        "ricerca_erc1",
        "ricerca_erc1__descrizione",
        "ricerca_erc1__ricerca_erc0_cod",
    )
    erc0 = (
        researches_erc1.first()["ricerca_erc1__ricerca_erc0_cod"]
        if researches_erc1.exists()
        else None
    )
    researches_erc1_ids = researches_erc1.values_list("ricerca_erc1", flat=True)
    fields = ["id_ricerche_erc1_ls", "id_ricerche_erc1_pe", "id_ricerche_erc1_sh"]
    researches_erc1_ids = tuple(map(str, researches_erc1_ids))
    initial = {}
    if erc0 is not None:
        for field in fields:
            if erc0.lower() in field:
                initial[field] = researches_erc1_ids
                initial["erc0_selector"] = erc0
                break

    research_erc1_form = LaboratorioDatiErc1Form(initial=initial)

    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))

        research_erc1_form = LaboratorioDatiErc1Form(data=request.POST)
        if research_erc1_form.is_valid():
            erc0_selector = research_erc1_form.cleaned_data["erc0_selector"]
            selected_erc1_res_ids = research_erc1_form.cleaned_data.get(
                f"id_ricerche_erc1_{erc0_selector.lower()}", []
            )

            with edit_laboratory(request, laboratory):
                LaboratorioDatiErc1.objects.filter(
                    laboratorio_dati_base=laboratory_id
                ).exclude(ricerca_erc1__in=selected_erc1_res_ids).delete()

                current_erc1_res_ids = {
                    str(i)
                    for i in LaboratorioDatiErc1.objects.filter(
                        laboratorio_dati_base=laboratory_id
                    ).values_list("ricerca_erc1", flat=True)
                }

                to_add = set(selected_erc1_res_ids) - current_erc1_res_ids
                for research in RicercaErc1.objects.filter(id__in=to_add):
                    LaboratorioDatiErc1.objects.create(
                        laboratorio_dati_base=laboratory,
                        ricerca_erc1=research,
                        dt_mod=datetime.date.today(),
                        id_user_mod=request.user,
                    )

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Edited ERC classification"),
            )

            messages.add_message(
                request, messages.SUCCESS, _("ERC classification edited successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, research_erc1_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-researches-erc1-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): _("ERC classification"),
    }
    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": breadcrumbs,
            "forms": (research_erc1_form,),
            "laboratory": laboratory,
            "erc_form": 1,
            "pending_list": _pending_erc1(laboratory),
            "item_label": _("ERC classification"),
            "edit": 1,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


# Can be viewed by validators but not modified
@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_locations_edit(
    request,
    data_id,
    laboratory_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    location = get_object_or_404(
        LaboratorioUbicazione, pk=data_id, laboratorio_dati_base=laboratory
    )
    location_form = LaboratorioUbicazioneForm(instance=location)

    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))

        location_form = LaboratorioUbicazioneForm(instance=location, data=request.POST)
        if location_form.is_valid():
            with edit_laboratory(request, laboratory):
                location = location_form.save(commit=False)
                location.dt_mod = datetime.date.today()
                location.id_user_mod = request.user
                location.save()

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Edited laboratory location"),
            )

            messages.add_message(
                request, messages.SUCCESS, _("Location edited successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, location_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-locations-edit",
            kwargs={"laboratory_id": laboratory_id, "data_id": data_id},
        ): _("Location"),
    }
    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": breadcrumbs,
            "forms": (location_form,),
            "item_label": _("Location"),
            "edit": 1,
            "laboratory": laboratory,
            "pending_row": _annotate_form_with_row(
                location_form, laboratory, "locations", location
            ),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_locations_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    location_form = LaboratorioUbicazioneForm()
    if request.POST:
        location_form = LaboratorioUbicazioneForm(data=request.POST)
        if location_form.is_valid():
            with edit_laboratory(request, laboratory):
                location = location_form.save(commit=False)
                location.laboratorio_dati_base = laboratory
                location.dt_mod = datetime.date.today()
                location.id_user_mod = request.user
                location.save()

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Added laboratory location"),
            )

            messages.add_message(
                request, messages.SUCCESS, _("Location added successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, location_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-locations-new",
            kwargs={"laboratory_id": laboratory_id},
        ): _("Locations"),
    }
    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": breadcrumbs,
            "forms": (location_form,),
            "laboratory": laboratory,
            "item_label": _("Location"),
            "edit": 0,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_locations_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    location = get_object_or_404(
        LaboratorioUbicazione, pk=data_id, laboratorio_dati_base=laboratory
    )

    with edit_laboratory(request, laboratory):
        location.delete()

    log_action(
        user=request.user, obj=laboratory, flag=CHANGE, msg=_("Deleted location")
    )

    messages.add_message(request, messages.SUCCESS, _("Location removed successfully"))
    return _redirect_to_laboratory(laboratory_id)


def _equipment_breadcrumbs(laboratory, label, url):
    return {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory.pk},
        ): laboratory.nome_laboratorio,
        url: label,
    }


def _save_equipment(request, laboratory, equipment_form, item_form):
    """
    Salva scheda (anagrafica), assegnazione e rischi dell'attrezzatura.
    Va chiamata dentro edit_laboratory: il laboratorio torna da approvare.
    """
    today = datetime.date.today()

    item = item_form.save(commit=False)
    item.dt_mod = today
    item.id_user_mod = request.user
    item.save()

    equipment = equipment_form.save(commit=False)
    equipment.laboratorio_dati_base = laboratory
    equipment.anagrafica_attrezzature = item
    equipment.dt_mod = today
    equipment.id_user_mod = request.user
    equipment.save()

    selected = {r.pk for r in equipment_form.cleaned_data.get("rischi") or []}
    current = set(equipment.rischi.values_list("tipo_rischio_id", flat=True))
    equipment.rischi.exclude(tipo_rischio_id__in=selected).delete()
    LaboratorioAttrezzatureRischi.objects.bulk_create(
        [
            LaboratorioAttrezzatureRischi(
                laboratorio_attrezzature=equipment,
                tipo_rischio_id=risk_id,
                id_user_mod=request.user,
                dt_mod=timezone.now(),
            )
            for risk_id in sorted(selected - current)
        ]
    )
    return equipment


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_equipment_edit(
    request,
    data_id,
    laboratory_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    equipment = get_object_or_404(
        LaboratorioAttrezzature, pk=data_id, laboratorio_dati_base=laboratory
    )
    item = equipment.anagrafica_attrezzature
    equipment_form = LaboratorioAttrezzatureForm(
        instance=equipment, laboratory=laboratory
    )
    item_form = LaboratorioAnagraficaAttrezzatureForm(
        instance=item, laboratory=laboratory
    )

    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))

        equipment_form = LaboratorioAttrezzatureForm(
            instance=equipment, laboratory=laboratory, data=request.POST
        )
        item_form = LaboratorioAnagraficaAttrezzatureForm(
            instance=item, laboratory=laboratory, data=request.POST
        )
        if equipment_form.is_valid() and item_form.is_valid():
            with edit_laboratory(request, laboratory):
                _save_equipment(request, laboratory, equipment_form, item_form)

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Edited laboratory equipment"),
            )
            messages.add_message(
                request, messages.SUCCESS, _("Equipment edited successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, equipment_form, item_form)

    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": _equipment_breadcrumbs(
                laboratory,
                _("Equipment"),
                reverse(
                    "laboratories_new:management:laboratory-equipment-edit",
                    kwargs={"laboratory_id": laboratory_id, "data_id": data_id},
                ),
            ),
            "forms": (item_form, equipment_form),
            "item_label": _("Equipment"),
            "edit": 1,
            "laboratory": laboratory,
            "pending_row": _annotate_form_with_row(
                equipment_form,
                laboratory,
                "equipment",
                equipment,
                extra_forms=(item_form,),
            ),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    equipment_form = LaboratorioAttrezzatureForm(laboratory=laboratory)
    item_form = LaboratorioAnagraficaAttrezzatureForm(laboratory=laboratory)
    if request.POST:
        equipment_form = LaboratorioAttrezzatureForm(
            laboratory=laboratory, data=request.POST
        )
        item_form = LaboratorioAnagraficaAttrezzatureForm(
            laboratory=laboratory, data=request.POST
        )
        if equipment_form.is_valid() and item_form.is_valid():
            with edit_laboratory(request, laboratory):
                _save_equipment(request, laboratory, equipment_form, item_form)

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Added laboratory equipment"),
            )
            messages.add_message(
                request, messages.SUCCESS, _("Equipment added successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, equipment_form, item_form)

    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": _equipment_breadcrumbs(
                laboratory,
                _("Equipment"),
                reverse(
                    "laboratories_new:management:laboratory-equipment-new",
                    kwargs={"laboratory_id": laboratory_id},
                ),
            ),
            "forms": (item_form, equipment_form),
            "laboratory": laboratory,
            "item_label": _("Equipment"),
            "edit": 0,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    equipment = get_object_or_404(
        LaboratorioAttrezzature, pk=data_id, laboratorio_dati_base=laboratory
    )
    item = equipment.anagrafica_attrezzature

    with edit_laboratory(request, laboratory):
        equipment.delete()  # i rischi vengono cancellati in cascata
        # la scheda si cancella se non e' assegnata ad altri laboratori
        if item is not None and not item.assegnazioni.exists():
            item.delete()

    log_action(
        user=request.user, obj=laboratory, flag=CHANGE, msg=_("Deleted equipment")
    )

    messages.add_message(
        request, messages.SUCCESS, _("Equipment removed successfully")
    )
    return _redirect_to_laboratory(laboratory_id)


# --------------------------------------------------------------------------
# Sotto-voci (comitato, accreditamenti dei servizi, progetti e manutenzioni
# delle attrezzature): stesso schema nuovo / modifica / elimina
# --------------------------------------------------------------------------


def _sub_item_page(
    request,
    laboratory,
    *,
    forms,
    label,
    url,
    edit,
    my_offices,
    is_validator,
    pending_row=None,
    template="laboratories_new/laboratory_unique_form.html",
    extra=None,
):
    context = {
        "breadcrumbs": _equipment_breadcrumbs(laboratory, label, url),
        "forms": forms,
        "item_label": label,
        "edit": int(edit),
        "laboratory": laboratory,
        "pending_row": pending_row,
        "user_roles": _get_user_roles(request, laboratory, my_offices, is_validator),
    }
    context.update(extra or {})
    return render(request, template, context)


def _save_sub_item(request, laboratory, forms, save, log_msg, success_msg):
    """
    Se i form sono validi salva (dentro edit_laboratory: il laboratorio torna
    da approvare), registra il log e torna alla pagina del laboratorio.
    Altrimenti mostra gli errori e ritorna None.
    """
    if all(f.is_valid() for f in forms):
        with edit_laboratory(request, laboratory):
            save()
        log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=log_msg)
        messages.add_message(request, messages.SUCCESS, success_msg)
        return _redirect_to_laboratory(laboratory.pk)
    _show_form_errors(request, *forms)
    return None


def _delete_sub_item(request, laboratory, obj, log_msg, success_msg, after=None):
    """after: eseguita dopo la cancellazione, nella stessa transazione."""
    with edit_laboratory(request, laboratory):
        obj.delete()
        if after is not None:
            after()
    log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=log_msg)
    messages.add_message(request, messages.SUCCESS, success_msg)
    return _redirect_to_laboratory(laboratory.pk)


def _url(name, **kwargs):
    return reverse(f"laboratories_new:management:{name}", kwargs=kwargs)


# --- comitato di gestione -------------------------------------------------


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_committee_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    form = LaboratorioComitatoGestioneNewForm(required=True)
    member = None
    if request.POST:
        form = LaboratorioComitatoGestioneNewForm(data=request.POST, required=True)
        if form.is_valid():
            member = get_object_or_404(
                _personale_qs(),
                matricola=get_personale_matricola(form.cleaned_data["choosen_person"]),
            )
            start = form.cleaned_data["data_inizio"] or datetime.date.today()
            for error in committee_errors(
                member, laboratory, start, form.cleaned_data["data_fine"]
            ):
                form.add_error(None, error)

        def save():
            LaboratorioComitatoGestione.objects.create(
                laboratorio_dati_base=laboratory,
                matricola_personale=member,
                data_inizio=form.cleaned_data["data_inizio"] or datetime.date.today(),
                data_fine=form.cleaned_data["data_fine"],
                dt_mod=datetime.date.today(),
                id_user_mod=request.user,
            )

        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            save,
            _("Added management committee member"),
            _("Committee member added successfully"),
        )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Management committee member"),
        url=_url("laboratory-committee-new", laboratory_id=laboratory_id),
        edit=False,
        my_offices=my_offices,
        is_validator=is_validator,
        template="laboratories_new/laboratory_choose_internal_person.html",
        extra={
            "form": form,
            "choosen_person": member,
            "url": reverse("addressbook:apiv1:addressbook-list"),
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_committee_edit(
    request, laboratory_id, data_id, laboratory=None, my_offices=None, is_validator=False
):
    member = get_object_or_404(
        LaboratorioComitatoGestione.objects.select_related(
            "matricola_personale"
        ).defer(*_PERSONALE_DEFER),
        pk=data_id,
        laboratorio_dati_base=laboratory,
    )
    form = LaboratorioComitatoGestioneForm(instance=member)
    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))
        form = LaboratorioComitatoGestioneForm(instance=member, data=request.POST)
        if form.is_valid() and member.matricola_personale is not None:
            for error in committee_errors(
                member.matricola_personale,
                laboratory,
                form.cleaned_data["data_inizio"],
                form.cleaned_data["data_fine"],
                exclude_pk=member.pk,
            ):
                form.add_error(None, error)

        def save():
            obj = form.save(commit=False)
            obj.dt_mod = datetime.date.today()
            obj.id_user_mod = request.user
            obj.save()

        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            save,
            _("Edited management committee member"),
            _("Committee member edited successfully"),
        )
        if response:
            return response

    person = member.matricola_personale
    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Management committee member"),
        url=_url("laboratory-committee-edit", laboratory_id=laboratory_id, data_id=data_id),
        edit=True,
        my_offices=my_offices,
        is_validator=is_validator,
        pending_row=_annotate_form_with_row(form, laboratory, "committee", member),
        extra={
            "subtitle": f"{person.cognome} {person.nome}" if person else None,
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_committee_delete(
    request, laboratory_id, data_id, laboratory=None, my_offices=None, is_validator=False
):
    member = get_object_or_404(
        LaboratorioComitatoGestione, pk=data_id, laboratorio_dati_base=laboratory
    )
    return _delete_sub_item(
        request,
        laboratory,
        member,
        _("Deleted management committee member"),
        _("Committee member removed successfully"),
    )


# --- accreditamenti dei servizi -------------------------------------------


def _accreditation_save(request, form, service):
    def save():
        obj = form.save(commit=False)
        obj.laboratorio_servizi = service
        obj.dt_mod = datetime.date.today()
        obj.id_user_mod = request.user
        obj.save()

    return save


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_accreditation_new(
    request, laboratory_id, service_id, laboratory=None, my_offices=None, is_validator=False
):
    service = get_object_or_404(
        LaboratorioServizi, pk=service_id, laboratorio_dati_base=laboratory
    )
    form = LaboratorioServiziAccreditamentoForm()
    if request.POST:
        form = LaboratorioServiziAccreditamentoForm(data=request.POST)
        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            _accreditation_save(request, form, service),
            _("Added service accreditation"),
            _("Accreditation added successfully"),
        )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Accreditation"),
        url=_url(
            "laboratory-accreditation-new",
            laboratory_id=laboratory_id,
            service_id=service_id,
        ),
        edit=False,
        my_offices=my_offices,
        is_validator=is_validator,
        extra={"subtitle": str(service.laboratorio_anagrafica_servizi or "")},
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_accreditation_edit(
    request,
    laboratory_id,
    service_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    accreditation = get_object_or_404(
        LaboratorioServiziAccreditamento.objects.select_related(
            "laboratorio_servizi__laboratorio_anagrafica_servizi"
        ),
        pk=data_id,
        laboratorio_servizi_id=service_id,
        laboratorio_servizi__laboratorio_dati_base=laboratory,
    )
    service = accreditation.laboratorio_servizi
    form = LaboratorioServiziAccreditamentoForm(instance=accreditation)
    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))
        form = LaboratorioServiziAccreditamentoForm(
            instance=accreditation, data=request.POST
        )
        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            _accreditation_save(request, form, service),
            _("Edited service accreditation"),
            _("Accreditation edited successfully"),
        )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Accreditation"),
        url=_url(
            "laboratory-accreditation-edit",
            laboratory_id=laboratory_id,
            service_id=service_id,
            data_id=data_id,
        ),
        edit=True,
        my_offices=my_offices,
        is_validator=is_validator,
        extra={"subtitle": str(service.laboratorio_anagrafica_servizi or "")},
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_accreditation_delete(
    request,
    laboratory_id,
    service_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    accreditation = get_object_or_404(
        LaboratorioServiziAccreditamento,
        pk=data_id,
        laboratorio_servizi_id=service_id,
        laboratorio_servizi__laboratorio_dati_base=laboratory,
    )
    return _delete_sub_item(
        request,
        laboratory,
        accreditation,
        _("Deleted service accreditation"),
        _("Accreditation removed successfully"),
    )


# --- progetti e manutenzioni delle attrezzature ---------------------------


def _equipment_item(laboratory, equipment_id):
    """Scheda (anagrafica) di un'attrezzatura del laboratorio, o 404."""
    equipment = get_object_or_404(
        LaboratorioAttrezzature.objects.select_related("anagrafica_attrezzature"),
        pk=equipment_id,
        laboratorio_dati_base=laboratory,
    )
    if equipment.anagrafica_attrezzature is None:
        raise Http404(_("The equipment has no data sheet: edit and save it first"))
    return equipment.anagrafica_attrezzature


def ripartisci_quote_progetti(item, user=None):
    """
    Ripartisce la proprieta' dell'attrezzatura in parti uguali tra i suoi
    progetti: 1 progetto 100%, 2 progetti 50% ciascuno, e cosi' via. La quota
    e' un intero: il resto va ai primi progetti inseriti (3 -> 34, 33, 33),
    cosi' la somma e' sempre 100.
    """
    links = list(
        LaboratorioAttrezzaturaProgetto.objects.filter(
            anagrafica_attrezzatura=item
        ).order_by("id")
    )
    if not links:
        return
    base, resto = divmod(100, len(links))
    for i, link in enumerate(links):
        quota = base + (1 if i < resto else 0)
        if link.quota_proprieta != quota:
            link.quota_proprieta = quota
            if user is not None:
                link.id_user_mod = user
            link.save(update_fields=["quota_proprieta", "id_user_mod"])


PROJECT_MODE_NEW = "new"


def _project_save(request, form, item, new_project_form=None):
    """
    Collega il progetto all'attrezzatura e ridistribuisce le quote. Con
    new_project_form il progetto viene prima creato in anagrafica.
    """

    def save():
        obj = form.instance
        if new_project_form is not None:
            project = new_project_form.save(commit=False)
            project.dt_mod = datetime.date.today()
            project.id_user_mod = request.user
            project.save()
            obj.anagrafica_progetto = project
        else:
            obj = form.save(commit=False)
        obj.anagrafica_attrezzatura = item
        # DT_MOD nel DB e' un intero (errore nel DDL): non si valorizza
        obj.id_user_mod = request.user
        obj.save()
        ripartisci_quote_progetti(item, request.user)

    return save


def _equipment_project_form_page(
    request, laboratory, item, *, url, my_offices, is_validator, log_msg, success_msg
):
    """
    Pagina "Progetto" di un'attrezzatura: si collega un progetto esistente
    oppure se ne inserisce uno nuovo (scheda "Nuovo progetto"). I progetti
    e i collegamenti non si modificano da qui: un collegamento si toglie e
    se ne aggiunge un altro.
    """
    form = LaboratorioAttrezzaturaProgettoForm(item=item)
    new_form = LaboratorioNuovoProgettoForm()
    mode = "existing"
    if request.POST:
        mode = request.POST.get("project_mode") or "existing"
        if mode == PROJECT_MODE_NEW:
            new_form = LaboratorioNuovoProgettoForm(data=request.POST)
            response = _save_sub_item(
                request, laboratory, (new_form,),
                _project_save(request, form, item, new_project_form=new_form),
                log_msg, success_msg,
            )
        else:
            form = LaboratorioAttrezzaturaProgettoForm(item=item, data=request.POST)
            response = _save_sub_item(
                request, laboratory, (form,),
                _project_save(request, form, item),
                log_msg, success_msg,
            )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Project"),
        url=url,
        edit=False,
        my_offices=my_offices,
        is_validator=is_validator,
        template="laboratories_new/laboratory_equipment_project.html",
        extra={
            "subtitle": str(item),
            "form": form,
            "new_form": new_form,
            "project_mode": mode,
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_project_new(
    request, laboratory_id, equipment_id, laboratory=None, my_offices=None, is_validator=False
):
    item = _equipment_item(laboratory, equipment_id)
    return _equipment_project_form_page(
        request,
        laboratory,
        item,
        url=_url(
            "laboratory-equipment-project-new",
            laboratory_id=laboratory_id,
            equipment_id=equipment_id,
        ),
        my_offices=my_offices,
        is_validator=is_validator,
        log_msg=_("Added equipment project"),
        success_msg=_("Project added successfully"),
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_project_delete(
    request,
    laboratory_id,
    equipment_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    item = _equipment_item(laboratory, equipment_id)
    link = get_object_or_404(
        LaboratorioAttrezzaturaProgetto, pk=data_id, anagrafica_attrezzatura=item
    )
    return _delete_sub_item(
        request,
        laboratory,
        link,
        _("Deleted equipment project"),
        _("Project removed successfully"),
        # le quote si ridistribuiscono tra i progetti rimasti
        after=lambda: ripartisci_quote_progetti(item, request.user),
    )


def _maintenance_save(request, form, item):
    def save():
        obj = form.save(commit=False)
        obj.anagrafica_attrezzature = item
        obj.dt_mod = datetime.date.today()
        obj.id_user_mod = request.user
        obj.save()

    return save


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_maintenance_new(
    request, laboratory_id, equipment_id, laboratory=None, my_offices=None, is_validator=False
):
    item = _equipment_item(laboratory, equipment_id)
    form = LaboratorioAttrezzatureManutenzioniForm()
    if request.POST:
        form = LaboratorioAttrezzatureManutenzioniForm(data=request.POST)
        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            _maintenance_save(request, form, item),
            _("Added equipment maintenance"),
            _("Maintenance added successfully"),
        )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Maintenance"),
        url=_url(
            "laboratory-equipment-maintenance-new",
            laboratory_id=laboratory_id,
            equipment_id=equipment_id,
        ),
        edit=False,
        my_offices=my_offices,
        is_validator=is_validator,
        extra={"subtitle": str(item)},
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_equipment_maintenance_edit(
    request,
    laboratory_id,
    equipment_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    item = _equipment_item(laboratory, equipment_id)
    maintenance = get_object_or_404(
        LaboratorioAttrezzatureManutenzioni, pk=data_id, anagrafica_attrezzature=item
    )
    form = LaboratorioAttrezzatureManutenzioniForm(instance=maintenance)
    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))
        form = LaboratorioAttrezzatureManutenzioniForm(
            instance=maintenance, data=request.POST
        )
        response = _save_sub_item(
            request,
            laboratory,
            (form,),
            _maintenance_save(request, form, item),
            _("Edited equipment maintenance"),
            _("Maintenance edited successfully"),
        )
        if response:
            return response

    return _sub_item_page(
        request,
        laboratory,
        forms=(form,),
        label=_("Maintenance"),
        url=_url(
            "laboratory-equipment-maintenance-edit",
            laboratory_id=laboratory_id,
            equipment_id=equipment_id,
            data_id=data_id,
        ),
        edit=True,
        my_offices=my_offices,
        is_validator=is_validator,
        extra={"subtitle": str(item)},
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_equipment_maintenance_delete(
    request,
    laboratory_id,
    equipment_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    item = _equipment_item(laboratory, equipment_id)
    maintenance = get_object_or_404(
        LaboratorioAttrezzatureManutenzioni, pk=data_id, anagrafica_attrezzature=item
    )
    return _delete_sub_item(
        request,
        laboratory,
        maintenance,
        _("Deleted equipment maintenance"),
        _("Maintenance removed successfully"),
    )


def _staff_member_new(
    request, laboratory, my_offices, is_validator, *, role, url_name, item_label,
    log_msg, success_msg,
):
    """
    Tecnici e ricercatori: persona interna (rubrica) o esterna (solo nome),
    con ruolo fisso. Piu' persone per ruolo; la stessa persona non puo' avere
    due volte lo stesso ruolo in corso nel laboratorio.
    """
    person = None
    internal_form = ChoosenPersonForm(required=True)
    external_form = LaboratorioPersonaleForm()

    if request.POST:
        internal_form = ChoosenPersonForm(data=request.POST, required=True)
        external_form = LaboratorioPersonaleForm(data=request.POST)
        if request.POST.get("choosen_person"):
            form = internal_form
        else:
            form = external_form

        if form.is_valid() and _already_has_role(laboratory, role[0], form):
            form.add_error(None, _ALREADY_HAS_ROLE)

        if form.is_valid():
            today = datetime.date.today()

            with edit_laboratory(request, laboratory):
                lab_role = _get_or_create_role(request, role[0], role[1], today)

                if form.cleaned_data.get("choosen_person"):
                    person = get_object_or_404(
                        _personale_qs(),
                        matricola=get_personale_matricola(
                            form.cleaned_data["choosen_person"]
                        ),
                    )
                    nome_cognome = f"{person.cognome} {person.nome}"
                else:
                    nome_cognome = form.cleaned_data["laboratory_staff"]

                LaboratorioAffiliati.objects.create(
                    laboratorio_dati_base=laboratory,
                    matricola_personale=person,
                    nome_cognome=nome_cognome,
                    laboratorio_ruolo=lab_role,
                    data_inizio=today,
                    dt_mod=today,
                    id_user_mod=request.user,
                )

            log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=log_msg)
            messages.add_message(request, messages.SUCCESS, success_msg)
            return _redirect_to_laboratory(laboratory.pk)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory.pk},
        ): laboratory.nome_laboratorio,
        reverse(url_name, kwargs={"laboratory_id": laboratory.pk}): item_label,
    }
    return render(
        request,
        "laboratories_new/laboratory_choose_person.html",
        {
            "breadcrumbs": breadcrumbs,
            "laboratory": laboratory,
            "choosen_person": person,
            "internal_form": internal_form,
            "external_form": external_form,
            "item_label": item_label,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
            "url": reverse("addressbook:apiv1:addressbook-list"),
        },
    )


def _staff_member_delete(request, laboratory, data_id, *, role, log_msg, success_msg):
    member = get_object_or_404(
        LaboratorioAffiliati,
        pk=data_id,
        laboratorio_dati_base=laboratory,
        laboratorio_ruolo__descr_ruolo_it=role[0],
    )

    with edit_laboratory(request, laboratory):
        member.delete()

    log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=log_msg)
    messages.add_message(request, messages.SUCCESS, success_msg)
    return _redirect_to_laboratory(laboratory.pk)


def _is_affiliate(row_role):
    """Affiliato: nessun ruolo o un ruolo non gestito nelle altre sezioni."""
    return not row_role or row_role not in NON_AFFILIATE_ROLES


def _affiliates_qs(laboratory):
    return LaboratorioAffiliati.objects.filter(laboratorio_dati_base=laboratory).filter(
        Q(laboratorio_ruolo__isnull=True)
        | ~Q(laboratorio_ruolo__descr_ruolo_it__in=NON_AFFILIATE_ROLES)
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_affiliates_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    """
    Affiliati: persone interne (rubrica) o esterne (solo nome), con un ruolo
    facoltativo scelto tra quelli esistenti (i nuovi ruoli li aggiunge
    l'amministratore). La stessa persona non puo' comparire due volte con lo
    stesso ruolo tra gli affiliati in corso.
    """
    person = None
    internal_form = ChoosenPersonForm(required=True)
    external_form = LaboratorioPersonaleForm()
    affiliate_form = LaboratorioAffiliatoForm()

    if request.POST:
        internal_form = ChoosenPersonForm(data=request.POST, required=True)
        external_form = LaboratorioPersonaleForm(data=request.POST)
        affiliate_form = LaboratorioAffiliatoForm(data=request.POST)
        if request.POST.get("choosen_person"):
            form = internal_form
        else:
            form = external_form

        if form.is_valid() and affiliate_form.is_valid():
            role = affiliate_form.cleaned_data["laboratorio_ruolo"]
            rows = _affiliates_qs(laboratory).filter(
                _not_ended(), laboratorio_ruolo=role
            )
            code = form.cleaned_data.get("choosen_person")
            if code:
                rows = rows.filter(
                    matricola_personale__matricola=get_personale_matricola(code)
                )
            else:
                rows = rows.filter(
                    matricola_personale__isnull=True,
                    nome_cognome__iexact=form.cleaned_data["laboratory_staff"].strip(),
                )
            if rows.exists():
                form.add_error(None, _ALREADY_HAS_ROLE)

        if form.is_valid() and affiliate_form.is_valid():
            today = datetime.date.today()

            if form.cleaned_data.get("choosen_person"):
                person = get_object_or_404(
                    _personale_qs(),
                    matricola=get_personale_matricola(
                        form.cleaned_data["choosen_person"]
                    ),
                )
                nome_cognome = f"{person.cognome} {person.nome}"
            else:
                nome_cognome = form.cleaned_data["laboratory_staff"].strip()

            with edit_laboratory(request, laboratory):
                LaboratorioAffiliati.objects.create(
                    laboratorio_dati_base=laboratory,
                    matricola_personale=person,
                    nome_cognome=nome_cognome,
                    ente_provenienza=affiliate_form.cleaned_data["ente_provenienza"]
                    or None,
                    laboratorio_ruolo=affiliate_form.cleaned_data["laboratorio_ruolo"],
                    data_inizio=today,
                    dt_mod=today,
                    id_user_mod=request.user,
                )

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Added laboratory affiliate"),
            )
            messages.add_message(
                request, messages.SUCCESS, _("Affiliate added successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form, affiliate_form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-affiliates-new",
            kwargs={"laboratory_id": laboratory_id},
        ): _("Affiliate"),
    }
    return render(
        request,
        "laboratories_new/laboratory_choose_person.html",
        {
            "breadcrumbs": breadcrumbs,
            "laboratory": laboratory,
            "choosen_person": person,
            "internal_form": internal_form,
            "external_form": external_form,
            "form": affiliate_form,
            "item_label": _("Affiliate"),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
            "url": reverse("addressbook:apiv1:addressbook-list"),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_affiliates_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    member = get_object_or_404(_affiliates_qs(laboratory), pk=data_id)

    with edit_laboratory(request, laboratory):
        member.delete()

    log_action(
        user=request.user, obj=laboratory, flag=CHANGE, msg=_("Deleted affiliate")
    )
    messages.add_message(
        request, messages.SUCCESS, _("Affiliate removed successfully")
    )
    return _redirect_to_laboratory(laboratory_id)


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_research_staff_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    return _staff_member_new(
        request,
        laboratory,
        my_offices,
        is_validator,
        role=ROLE_RESEARCHER,
        url_name="laboratories_new:management:laboratory-research-staff-new",
        item_label=_("Researcher"),
        log_msg=_("Added laboratory researcher"),
        success_msg=_("Researcher added successfully"),
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_research_staff_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    return _staff_member_delete(
        request,
        laboratory,
        data_id,
        role=ROLE_RESEARCHER,
        log_msg=_("Deleted researcher"),
        success_msg=_("Researcher removed successfully"),
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_technical_staff_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    return _staff_member_new(
        request,
        laboratory,
        my_offices,
        is_validator,
        role=ROLE_TECHNICIAN,
        url_name="laboratories_new:management:laboratory-technical-staff-new",
        item_label=_("Technician"),
        log_msg=_("Added laboratory technician"),
        success_msg=_("Technician added successfully"),
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_technical_staff_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    return _staff_member_delete(
        request,
        laboratory,
        data_id,
        role=ROLE_TECHNICIAN,
        log_msg=_("Deleted technician"),
        success_msg=_("Technician removed successfully"),
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_services_new(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    form = LaboratorioServiziForm()
    if request.POST:
        form = LaboratorioServiziForm(data=request.POST)
        if form.is_valid():
            with edit_laboratory(request, laboratory):
                service = form.save(commit=False)
                service.laboratorio_dati_base = laboratory
                service.dt_mod = datetime.date.today()
                service.id_user_mod = request.user
                service.save()

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Added service"),
            )

            messages.add_message(
                request, messages.SUCCESS, _("Service added successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-services-new",
            kwargs={"laboratory_id": laboratory_id},
        ): _("Service"),
    }
    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": breadcrumbs,
            "forms": (form,),
            "item_label": _("Service"),
            "laboratory": laboratory,
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@can_manage_laboratories
@can_view_laboratories
def laboratory_services_edit(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    service = get_object_or_404(
        LaboratorioServizi, pk=data_id, laboratorio_dati_base=laboratory
    )
    form = LaboratorioServiziForm(instance=service)

    if request.POST:
        if not _can_write(request, laboratory, my_offices):
            return custom_message(request, _("Permission denied"))

        form = LaboratorioServiziForm(data=request.POST, instance=service)

        if form.is_valid():
            with edit_laboratory(request, laboratory):
                service = form.save(commit=False)
                service.dt_mod = datetime.date.today()
                service.id_user_mod = request.user
                service.save()

            log_action(
                user=request.user,
                obj=laboratory,
                flag=CHANGE,
                msg=_("Edited service"),
            )

            messages.add_message(
                request, messages.SUCCESS, _("Service edited successfully")
            )
            return _redirect_to_laboratory(laboratory_id)

        else:  # pragma: no cover
            _show_form_errors(request, form)

    breadcrumbs = {
        reverse("generics:dashboard"): _("Dashboard"),
        reverse("laboratories_new:management:laboratories"): _("Laboratories"),
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory_id},
        ): laboratory.nome_laboratorio,
        reverse(
            "laboratories_new:management:laboratory-services-edit",
            kwargs={"laboratory_id": laboratory_id, "data_id": data_id},
        ): _("Service"),
    }
    return render(
        request,
        "laboratories_new/laboratory_unique_form.html",
        {
            "breadcrumbs": breadcrumbs,
            "forms": (form,),
            "laboratory": laboratory,
            "item_label": _("Service"),
            "edit": 1,
            "pending_row": _annotate_form_with_row(
                form, laboratory, "services", service
            ),
            "user_roles": _get_user_roles(
                request, laboratory, my_offices, is_validator
            ),
        },
    )


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_services_delete(
    request,
    laboratory_id,
    data_id,
    laboratory=None,
    my_offices=None,
    is_validator=False,
):
    service = get_object_or_404(
        LaboratorioServizi, pk=data_id, laboratorio_dati_base=laboratory
    )

    with edit_laboratory(request, laboratory):
        service.delete()

    log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=_("Deleted service"))

    messages.add_message(request, messages.SUCCESS, _("Service removed successfully"))
    return _redirect_to_laboratory(laboratory_id)


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
@can_edit_laboratories
def laboratory_request_approval(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    # il validatore approva direttamente: non richiede l'approvazione
    if is_validator and not request.user.is_superuser:
        return custom_message(request, _("Permission denied"))
    if laboratory.visibile:
        return custom_message(request, _("Laboratory is already approved"))

    # LaboratorioDipartimenti: facoltativi solo per il superuser (l'operatore
    # gestisce il laboratorio tramite i dipartimenti del suo ufficio)
    if (
        not request.user.is_superuser
        and not LaboratorioDipartimenti.objects.filter(
            _still_valid(), laboratorio_dati_base=laboratory
        ).exists()
    ):
        messages.add_message(
            request,
            messages.ERROR,
            _("Laboratory must have at least one Department"),
        )
        return _redirect_to_laboratory(laboratory_id)

    # LaboratorioDatiErc1
    if not LaboratorioDatiErc1.objects.filter(
        laboratorio_dati_base=laboratory
    ).exists():
        messages.add_message(
            request,
            messages.ERROR,
            _("Laboratory must have at least one ERC 1 Research"),
        )
        return _redirect_to_laboratory(laboratory_id)

    # LaboratorioUbicazione
    if not LaboratorioUbicazione.objects.filter(
        _still_valid(), laboratorio_dati_base=laboratory
    ).exists():
        messages.add_message(
            request, messages.ERROR, _("Laboratory must have at least one Location")
        )
        return _redirect_to_laboratory(laboratory_id)

    validators = OrganizationalStructureOfficeEmployee.objects.filter(
        office__is_active=True,
        office__name=OFFICE_LABORATORY_VALIDATORS,
        office__organizational_structure__is_active=True,
    ).values_list("employee_id__email", flat=True)

    validators = [v for v in set(validators) if v]
    lab_url = request.build_absolute_uri(
        reverse(
            "laboratories_new:management:laboratory-edit",
            kwargs={"laboratory_id": laboratory.id},
        )
    )

    if validators:
        send_mail(
            TO_VALIDATORS_EMAIL_SUBJECT,
            f"{TO_VALIDATORS_EMAIL_MESSAGE} {laboratory.nome_laboratorio} {lab_url}",
            settings.DEFAULT_FROM_EMAIL,
            validators,
            fail_silently=True,
        )
    else:
        logger.warning(
            "Nessun validatore a cui notificare la richiesta di approvazione "
            "del laboratorio %s",
            laboratory.pk,
        )

    log_action(
        user=request.user, obj=laboratory, flag=CHANGE, msg=LOG_REQUESTED_APPROVAL
    )

    messages.add_message(
        request, messages.SUCCESS, _("Request for approval sent successfully")
    )
    return _redirect_to_laboratory(laboratory_id)


@login_required
@require_POST
@can_manage_laboratories
@can_view_laboratories
def laboratory_approve(
    request, laboratory_id, laboratory=None, my_offices=None, is_validator=False
):
    if not (request.user.is_superuser or is_validator):
        return custom_message(request, _("Permission denied"))
    if laboratory.visibile:
        return custom_message(request, _("Laboratory is already approved"))

    # Rendo visibile il laboratorio e pubblico i dati attuali (nuovo snapshot)
    # nella stessa transazione: da qui l'API mostra la nuova versione
    with transaction.atomic():
        laboratory.visibile = True
        laboratory.user_mod = request.user
        laboratory.dt_mod = timezone.now()
        laboratory.save()
        refresh_snapshot(laboratory.pk, request.user)

    log_action(user=request.user, obj=laboratory, flag=CHANGE, msg=LOG_APPROVED)

    messages.add_message(
        request, messages.SUCCESS, _("Laboratory approved successfully")
    )
    return _redirect_to_laboratory(laboratory_id)

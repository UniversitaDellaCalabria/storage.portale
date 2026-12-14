from rest_framework import serializers
from generics.api.serializers import ReadOnlyModelSerializer
from .docs import examples
from drf_spectacular.utils import (
    extend_schema_field,
    extend_schema_serializer,
)
from laboratories_new.models import (
    LaboratorioDatiBase,
    AmbitiS3,
    LaboratorioInfrastruttura,
    TraiettorieS3,
)
from generics.utils import build_media_path

from addressbook.utils import add_email_addresses
from datetime import date

from laboratories_new.management.utils import (
    ROLE_SCIENTIFIC_DIRECTOR,
    STATUS_APPROVED,
    STATUS_TO_APPROVE,
    is_still_valid,
)


class LanguageMixin:
    def _lang(self):
        return self.context.get("language", "it")


def _full_name(p):
    return " ".join(x for x in (p.cognome, p.nome, p.middle_name) if x)


def _tr(lang, it, en):
    """Testo nella lingua richiesta, con fallback sull'italiano."""
    return en if lang != "it" and en else it


_MISSING = object()


def _email(pers):
    email = getattr(pers, "snapshot_email", _MISSING)
    return add_email_addresses(pers.cod_fis) if email is _MISSING else email


class LaboratoryCommonMixin:
    def _lang(self):
        return self.context.get("language", "it")

    # --- helper interni ---
    def _director(self, obj):
        """
        Responsabile scientifico (interno) in corso.

        LaboratorioResponsabile contiene anche altri ruoli (es. il preposto alla
        sicurezza): si filtra per ruolo e, se ce n'e' piu' di uno, vince il piu'
        recente. Il risultato e' messo in cache sull'oggetto: viene chiesto da
        piu' campi dello stesso serializer.
        """
        # vars(): Snap restituisce None per gli attributi mancanti, getattr no
        cached = vars(obj).get("_api_director", _MISSING)
        if cached is not _MISSING:
            return cached
        today = date.today()
        candidates = [
            r
            for r in getattr(obj, "responsabili", None) or []
            if r.matricola_personale
            and r.laboratorio_ruolo
            and r.laboratorio_ruolo.descr_ruolo_it == ROLE_SCIENTIFIC_DIRECTOR[0]
            and is_still_valid(r, today)
        ]
        candidates.sort(key=lambda r: (r.data_inizio or date.min, r.id or 0))
        director = candidates[-1].matricola_personale if candidates else None
        try:
            obj._api_director = director
        except AttributeError:  # pragma: no cover
            pass
        return director

    def _main_department(self, obj):
        deps = getattr(obj, "dipartimento_principale", [])
        return (
            deps[0].didattica_dipartimento
            if deps and deps[0].didattica_dipartimento
            else None
        )

    def _people(self, items, obj, tech):
        """
        Personale di ricerca o tecnico. Una persona puo' avere piu' ruoli (es.
        il responsabile scientifico anche come ricercatore): compare in ogni
        elenco del suo ruolo. Gli affiliati possono essere esterni: in quel
        caso c'e' solo il nome (e l'ente di provenienza).
        """
        lang = self._lang()
        out = []
        for p in items:
            pers = p.matricola_personale
            if pers:
                person = {"id": str(pers.id_ab), "name": _full_name(pers)}
            elif p.nome_cognome:
                person = {"id": None, "name": p.nome_cognome}
            else:
                continue
            extra = {"external": not pers, "institution": p.ente_provenienza}
            if tech:
                ruolo = p.laboratorio_ruolo
                out.append(
                    {
                        "matricola": person["id"],
                        "name": person["name"],
                        "ruolo": (
                            _tr(lang, ruolo.descr_ruolo_it, ruolo.descr_ruolo_en)
                            if ruolo
                            else None
                        ),
                        **extra,
                    }
                )
            else:
                out.append(
                    {
                        **person,
                        "email": _email(pers) if pers else [],
                        **extra,
                    }
                )
        return out

    @extend_schema_field(serializers.CharField())
    def get_visible(self, obj):
        # visibile = servito dallo snapshot in corso (anche se da approvare).
        # Stringa "True"/"False" come prima, per compatibilita' con i client
        return str(bool(vars(obj).get("published")))

    @extend_schema_field(serializers.CharField())
    def get_logo(self, obj):
        f = obj.nome_file_logo
        name = getattr(f, "name", f)  # FieldFile (dati live) oppure stringa (snapshot)
        return build_media_path(name) if name else None

    @extend_schema_field(serializers.CharField())
    def get_scientificDirectorId(self, obj):
        d = self._director(obj)
        return str(d.id_ab) if d else None

    @extend_schema_field(serializers.CharField())
    def get_interdepartmental(self, obj):
        return "SI" if getattr(obj, "other_dep", None) else "NO"

    @extend_schema_field(serializers.CharField())
    def get_area(self, obj):
        a = obj.ambito_s3_prevalente
        return _tr(self._lang(), a.denominazione_it, a.denominazione_en) if a else None

    @extend_schema_field(serializers.IntegerField())
    def get_infrastructureId(self, obj):
        return (
            obj.infrastruttura_riferimento.id
            if obj.infrastruttura_riferimento
            else None
        )

    @extend_schema_field(serializers.CharField())
    def get_infrastructureName(self, obj):
        i = obj.infrastruttura_riferimento
        return _tr(self._lang(), i.descrizione_it, i.descrizione_en) if i else None

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_extraDepartments(self, obj):
        lang = self._lang()
        deps = [
            d.didattica_dipartimento
            for d in getattr(obj, "other_dep", [])
            if d.didattica_dipartimento
        ]
        deps.sort(key=lambda d: (d.dip_des_it if lang == "it" else d.dip_des_eng) or "")
        return [
            {"id": d.dip_cod, "name": d.dip_des_it if lang == "it" else d.dip_des_eng}
            for d in deps
        ]

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_researchPersonnel(self, obj):
        return self._people(getattr(obj, "personale_ricerca", []), obj, tech=False)

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_techPersonnel(self, obj):
        return self._people(getattr(obj, "personale_tecnico", []), obj, tech=True)


class EquipmentFundSerializer(serializers.Serializer):
    name = serializers.CharField(allow_null=True)
    context = serializers.CharField(allow_null=True)


class EquipmentProjectSerializer(serializers.Serializer):
    name = serializers.CharField(allow_null=True)
    cup = serializers.CharField(allow_null=True)
    type = serializers.CharField(allow_null=True)
    fund = EquipmentFundSerializer(allow_null=True)
    ownershipShare = serializers.IntegerField(allow_null=True)


class EquipmentMaintenanceSerializer(serializers.Serializer):
    type = serializers.CharField(allow_null=True)
    plannedDate = serializers.DateField(allow_null=True)
    actualDate = serializers.DateField(allow_null=True)
    description = serializers.CharField(allow_null=True)
    performedBy = serializers.CharField(allow_null=True)
    cost = serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True)
    certificationDocument = serializers.CharField(allow_null=True)


class ResponsibleLaboratorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField(allow_null=True)


class AccreditationSerializer(serializers.Serializer):
    type = serializers.CharField(allow_null=True)
    body = serializers.CharField(allow_null=True)
    description = serializers.CharField(allow_null=True)
    startDate = serializers.DateField(allow_null=True)
    expiryDate = serializers.DateField(allow_null=True)


class OfferedServiceSerializer(serializers.Serializer):
    name = serializers.CharField(allow_null=True)
    description = serializers.CharField(allow_null=True)
    accreditations = AccreditationSerializer(many=True)


class CommitteeMemberSerializer(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField()
    email = serializers.ListField(child=serializers.CharField())
    startDate = serializers.DateField(allow_null=True)
    endDate = serializers.DateField(allow_null=True)


@extend_schema_serializer(component_name="LaboratoryEquipmentNew")
class EquipmentSerializer(serializers.Serializer):
    """Solo per la documentazione OpenAPI di LaboratorySerializer.equipment."""

    id = serializers.IntegerField()
    description = serializers.CharField(allow_null=True)
    brand = serializers.CharField(allow_null=True)
    model = serializers.CharField(allow_null=True)
    serialNumber = serializers.CharField(allow_null=True)
    acquisitionYear = serializers.IntegerField(allow_null=True)
    inventoryNumber = serializers.IntegerField(allow_null=True)
    positionInLab = serializers.CharField(allow_null=True)
    safetyDevice = serializers.BooleanField(allow_null=True)
    value = serializers.DecimalField(max_digits=20, decimal_places=2, allow_null=True)
    responsibleLaboratory = ResponsibleLaboratorySerializer(allow_null=True)
    projects = EquipmentProjectSerializer(many=True)
    maintenances = EquipmentMaintenanceSerializer(many=True)
    building = serializers.CharField(allow_null=True)
    floor = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_null=True)
    startDate = serializers.DateField(allow_null=True)
    endDate = serializers.DateField(allow_null=True)
    risks = serializers.ListField(child=serializers.CharField())


@extend_schema_serializer(component_name="LaboratoryNew", examples=examples.LABORATORY_SERIALIZER_EXAMPLE)
class LaboratorySerializer(LaboratoryCommonMixin, serializers.ModelSerializer):
    id = serializers.IntegerField()
    completionReferentId = serializers.SerializerMethodField()
    completionReferentName = serializers.SerializerMethodField()
    scientificDirectorId = serializers.SerializerMethodField()
    scientificDirectorName = serializers.SerializerMethodField()
    scientificDirectorEmail = serializers.SerializerMethodField()
    name = serializers.CharField(source="nome_laboratorio")
    acronym = serializers.CharField(source="acronimo")
    logo = serializers.SerializerMethodField()
    equipment = serializers.SerializerMethodField()
    departmentReferentId = serializers.SerializerMethodField()
    departmentReferentCod = serializers.SerializerMethodField()
    departmentReferentName = serializers.SerializerMethodField()
    infrastructureId = serializers.SerializerMethodField()
    infrastructureName = serializers.SerializerMethodField()
    interdepartmental = serializers.SerializerMethodField()
    extraDepartments = serializers.SerializerMethodField()
    area = serializers.SerializerMethodField()
    erc0 = serializers.SerializerMethodField()
    researchPersonnel = serializers.SerializerMethodField()
    techPersonnel = serializers.SerializerMethodField()
    offeredServices = serializers.SerializerMethodField()
    managementCommittee = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    URL = serializers.SerializerMethodField()
    visible = serializers.SerializerMethodField()

    # campi senza equivalente nel nuovo schema
    def get_completionReferentId(self, obj):
        return None

    def get_completionReferentName(self, obj):
        return None

    def _fund(self, fund):
        if not fund:
            return None
        lang = self._lang()
        context = fund.laboratorio_contesto_fondo
        return {
            "name": _tr(lang, fund.nome_fondo_it, fund.nome_fondo_en),
            "context": (
                _tr(lang, context.descrizione_it, context.descrizione_en)
                if context
                else None
            ),
        }

    def _project(self, link):
        lang = self._lang()
        project = link.anagrafica_progetto
        kind = project.tipo_progetto if project else None
        return {
            "name": project.nome_progetto if project else None,
            "cup": project.cup if project else None,
            "type": _tr(lang, kind.descrizione_it, kind.descrizione_en) if kind else None,
            "fund": self._fund(project.laboratorio_fondo) if project else None,
            "ownershipShare": link.quota_proprieta,
        }

    def _maintenance(self, m):
        kind = m.tipo_manutenzione
        return {
            "type": kind.tipo if kind else None,
            "plannedDate": m.data_prevista,
            "actualDate": m.data_effettiva,
            "description": m.descrizione,
            "performedBy": m.ente,
            "cost": str(m.costo) if m.costo is not None else None,
            "certificationDocument": m.doc_certificazione,
        }

    @extend_schema_field(EquipmentSerializer(many=True))
    def get_equipment(self, obj):
        """Attrezzature in corso (data_fine non passata) del laboratorio."""
        lang = self._lang()
        today = date.today()
        rows = [
            a
            for a in getattr(obj, "attrezzature", None) or []
            if is_still_valid(a, today) and a.anagrafica_attrezzature
        ]
        # nello snapshot il laboratorio responsabile e' salvato solo come id
        responsible_ids = {
            a.anagrafica_attrezzature.laboratorio_responsabile
            for a in rows
            if isinstance(a.anagrafica_attrezzature.laboratorio_responsabile, int)
        }
        names = dict(
            LaboratorioDatiBase.objects.filter(pk__in=responsible_ids).values_list(
                "id", "nome_laboratorio"
            )
        )
        out = []
        for a in rows:
            item = a.anagrafica_attrezzature
            place = a.anagrafica_ubicazione
            responsible = item.laboratorio_responsabile
            responsible_id = getattr(responsible, "pk", responsible)
            out.append(
                {
                    "id": a.id,
                    "description": _tr(lang, item.descrizione_it, item.descrizione_en),
                    "brand": item.marca,
                    "model": item.modello,
                    "serialNumber": item.serial_number,
                    "acquisitionYear": item.anno_acquisizione,
                    "inventoryNumber": item.numero_inventario,
                    "positionInLab": item.localizzazione_in_lab,
                    "safetyDevice": item.flag_presidio_sicurezza,
                    "value": str(item.valore) if item.valore is not None else None,
                    "responsibleLaboratory": (
                        {"id": responsible_id, "name": names.get(responsible_id)}
                        if responsible_id
                        else None
                    ),
                    "projects": [self._project(p) for p in item.progetti or []],
                    "maintenances": [
                        self._maintenance(m) for m in item.manutenzioni or []
                    ],
                    "building": place.edificio if place else None,
                    "floor": place.piano if place else None,
                    "note": a.note,
                    "startDate": a.data_inizio,
                    "endDate": a.data_fine,
                    "risks": [
                        _tr(lang, r.tipo_rischio.tipo_rischio_it, r.tipo_rischio.tipo_rischio_en)
                        for r in a.rischi or []
                        if r.tipo_rischio
                    ],
                }
            )
        return out

    @extend_schema_field(CommitteeMemberSerializer(many=True))
    def get_managementCommittee(self, obj):
        """Membri in corso del comitato di gestione."""
        today = date.today()
        out = []
        for m in getattr(obj, "comitato", None) or []:
            pers = m.matricola_personale
            if not pers or not is_still_valid(m, today):
                continue
            out.append(
                {
                    "id": str(pers.id_ab),
                    "name": _full_name(pers),
                    "email": _email(pers),
                    "startDate": m.data_inizio,
                    "endDate": m.data_fine,
                }
            )
        out.sort(key=lambda m: m["name"].casefold())
        return out

    def get_URL(self, obj):
        return None

    def get_scientificDirectorName(self, obj):
        d = self._director(obj)
        return _full_name(d) if d else None

    def get_scientificDirectorEmail(self, obj):
        d = self._director(obj)
        return _email(d) if d else None

    def get_departmentReferentId(self, obj):
        d = self._main_department(obj)
        return d.dip_id if d else None

    def get_departmentReferentCod(self, obj):
        d = self._main_department(obj)
        return d.dip_cod if d else None

    def get_departmentReferentName(self, obj):
        d = self._main_department(obj)
        return _tr(self._lang(), d.dip_des_it, d.dip_des_eng) if d else None

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_erc0(self, obj):
        lang = self._lang()
        return [
            {
                "idErc0": e.ricerca_erc1.ricerca_erc0_cod.erc0_cod,
                "description": _tr(
                    lang,
                    e.ricerca_erc1.ricerca_erc0_cod.description,
                    e.ricerca_erc1.ricerca_erc0_cod.description_en,
                ),
                "erc1List": [
                    {
                        "idErc1": e.ricerca_erc1.cod_erc1,
                        "description": e.ricerca_erc1.descrizione,
                    }
                ],
            }
            for e in getattr(obj, "erc0", [])
            if e.ricerca_erc1 and e.ricerca_erc1.ricerca_erc0_cod
        ]

    def _accreditation(self, acc):
        lang = self._lang()
        kind = acc.tipo_accreditamento
        return {
            "type": kind.tipo if kind else None,
            "body": kind.ente if kind else None,
            "description": (
                _tr(lang, kind.descrizione_it, kind.descrizione_en) if kind else None
            ),
            "startDate": acc.data_inizio,
            "expiryDate": acc.data_scadenza,
        }

    @extend_schema_field(OfferedServiceSerializer(many=True))
    def get_offeredServices(self, obj):
        lang = self._lang()
        out = []
        for s in getattr(obj, "servizi_offerti", []):
            a = s.laboratorio_anagrafica_servizi
            if not a:
                continue
            out.append(
                {
                    "name": _tr(lang, a.nome_servizio_it, a.nome_servizio_en),
                    "description": _tr(
                        lang,
                        s.descrizione_it or a.descrizione_servizio_it,
                        s.descrizione_en or a.descrizione_servizio_en,
                    ),
                    "accreditations": [
                        self._accreditation(acc) for acc in s.accreditamenti or []
                    ],
                }
            )
        return out

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_location(self, obj):
        ubic = getattr(obj, "ubicazione", None)
        if not ubic:
            return None
        return [
            {"building": s.edificio, "floor": s.piano, "note": s.note} for s in ubic
        ]

    class Meta:
        model = LaboratorioDatiBase
        fields = [
            "id",
            "completionReferentId",
            "completionReferentName",
            "scientificDirectorId",
            "scientificDirectorName",
            "scientificDirectorEmail",
            "name",
            "acronym",
            "logo",
            "equipment",
            "departmentReferentId",
            "departmentReferentCod",
            "departmentReferentName",
            "infrastructureId",
            "infrastructureName",
            "interdepartmental",
            "extraDepartments",
            "area",
            "erc0",
            "researchPersonnel",
            "techPersonnel",
            "offeredServices",
            "managementCommittee",
            "location",
            "URL",
            "visible",
        ]


@extend_schema_serializer(component_name="LaboratoriesNew", examples=examples.LABORATORIES_SERIALIZER_EXAMPLE)
class LaboratoriesSerializer(LaboratoryCommonMixin, serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField(source="nome_laboratorio")
    acronym = serializers.CharField(source="acronimo")
    logo = serializers.SerializerMethodField()
    area = serializers.SerializerMethodField()
    departmentName = serializers.SerializerMethodField()
    departmentId = serializers.SerializerMethodField()
    departmentCod = serializers.SerializerMethodField()
    interdepartmental = serializers.SerializerMethodField()
    extraDepartments = serializers.SerializerMethodField()
    infrastructureId = serializers.SerializerMethodField()
    infrastructureName = serializers.SerializerMethodField()
    dimension = serializers.SerializerMethodField()
    scientificDirector = serializers.SerializerMethodField()
    scientificDirectorId = serializers.SerializerMethodField()
    researchPersonnel = serializers.SerializerMethodField()
    techPersonnel = serializers.SerializerMethodField()
    scopes = serializers.SerializerMethodField()
    visible = serializers.SerializerMethodField()
    inEdit = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_status(self, obj):
        # chi non gestisce il laboratorio vede solo lo snapshot in corso, che e'
        # per definizione la versione approvata
        return getattr(obj, "lab_status", None) or STATUS_APPROVED

    @extend_schema_field(serializers.BooleanField())
    def get_inEdit(self, obj):
        return getattr(obj, "lab_status", None) == STATUS_TO_APPROVE

    def get_departmentName(self, obj) -> str | None:
        d = self._main_department(obj)
        return _tr(self._lang(), d.dip_des_it, d.dip_des_eng) if d else None

    def get_departmentId(self, obj) -> int | None:
        d = self._main_department(obj)
        return d.dip_id if d else None

    def get_departmentCod(self, obj) -> str | None:
        d = self._main_department(obj)
        return d.dip_cod if d else None

    def get_scientificDirector(self, obj) -> str | None:
        d = self._director(obj)
        return _full_name(d) if d else None

    def get_dimension(self, obj) -> str | None:
        ubic = getattr(obj, "ubicazione", None)
        if not ubic:
            return None
        # total = sum(u.superficie_mq or 0 for u in ubic)
        total = sum(0 for u in ubic)
        return str(total) if total else None

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_scopes(self, obj):
        lang = self._lang()
        seen = {}
        for s in getattr(obj, "servizi_offerti", None) or []:
            t = s.traiettoria_s3
            if t and t.id not in seen:
                seen[t.id] = {
                    "id": t.id,
                    "description": _tr(lang, t.denominazione_it, t.denominazione_en),
                }
        return list(seen.values())

    class Meta:
        model = LaboratorioDatiBase
        fields = [
            "id",
            "name",
            "acronym",
            "logo",
            "area",
            "departmentName",
            "departmentId",
            "departmentCod",
            "interdepartmental",
            "extraDepartments",
            "infrastructureId",
            "infrastructureName",
            "dimension",
            "scientificDirector",
            "scientificDirectorId",
            "researchPersonnel",
            "techPersonnel",
            "visible",
            "inEdit",
            "status",
        ]


@extend_schema_serializer(component_name="LaboratoriesAreaNew", examples=examples.LABORATORIES_AREA_SERIALIZER_EXAMPLE)
class LaboratoriesAreaSerializer(LanguageMixin, ReadOnlyModelSerializer):
    id = serializers.IntegerField()
    area = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_area(self, obj):
        return _tr(self._lang(), obj.denominazione_it, obj.denominazione_en)

    class Meta:
        model = AmbitiS3
        fields = ["id", "area"]


@extend_schema_serializer(component_name="LaboratoriesScopesNew")
class LaboratoriesScopesSerializer(LanguageMixin, ReadOnlyModelSerializer):
    id = serializers.IntegerField()
    description = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_description(self, obj):
        return _tr(self._lang(), obj.denominazione_it, obj.denominazione_en)

    class Meta:
        model = TraiettorieS3
        fields = ["id", "description"]


@extend_schema_serializer(component_name="InfrastructuresNew", examples=examples.INFRASTRUCTURE_SERIALIZER_EXAMPLE)
class InfrastructuresSerializer(LanguageMixin, ReadOnlyModelSerializer):
    id = serializers.IntegerField()
    description = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_description(self, obj):
        return _tr(self._lang(), obj.descrizione_it, obj.descrizione_en)

    class Meta:
        model = LaboratorioInfrastruttura
        fields = ["id", "description"]


class _ErcBaseSerializer(LanguageMixin, serializers.Serializer):
    idErc0 = serializers.CharField(source="erc0_cod")
    description = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_description(self, obj):
        return _tr(self._lang(), obj["description"], obj.get("description_en"))


@extend_schema_serializer(component_name="Erc0ListNew", examples=examples.ERC0_SERIALIZER_EXAMPLE)
class Erc0ListSerializer(_ErcBaseSerializer):
    pass


@extend_schema_serializer(component_name="Erc1ListNew", examples=examples.ERC1_SERIALIZER_EXAMPLE)
class Erc1ListSerializer(_ErcBaseSerializer):
    erc1List = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_erc1List(self, obj):
        return [
            {"codErc1": e["cod_erc1"], "description": e["descrizione"]}
            for e in obj.get("erc1_list", [])
        ]


@extend_schema_serializer(component_name="Erc2ListNew", examples=examples.ERC2_SERIALIZER_EXAMPLE)
class Erc2ListSerializer(_ErcBaseSerializer):
    erc1List = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_erc1List(self, obj):
        return [
            {
                "codErc1": e["cod_erc1"],
                "description": e["descrizione"],
                "erc2List": [
                    {"codErc2": x["cod_erc2"], "description": x["descrizione"]}
                    for x in e.get("erc2_list", [])
                ],
            }
            for e in obj.get("erc1_list", [])
        ]


@extend_schema_serializer(component_name="Aster1ListNew", examples=examples.ASTER1_SERIALIZER_EXAMPLE)
class Aster1ListSerializer(_ErcBaseSerializer):
    aster1_list = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_aster1_list(self, obj):
        return [
            {"idAster1": a["id"], "description": a["descrizione"]}
            for a in obj.get("aster1_list", [])
        ]


@extend_schema_serializer(component_name="Aster2ListNew", examples=examples.ASTER2_SERIALIZER_EXAMPLE)
class Aster2ListSerializer(_ErcBaseSerializer):
    aster1_list = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_aster1_list(self, obj):
        return [
            {
                "idAster1": a["id"],
                "description": a["descrizione"],
                "aster2_list": [
                    {"idAster2": a2["id"], "description": a2["descrizione"]}
                    for a2 in a.get("aster2_list", [])
                ],
            }
            for a in obj.get("aster1_list", [])
        ]

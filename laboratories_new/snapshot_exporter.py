import json
import logging
from functools import lru_cache

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, models

from laboratories_new.models import (
    LaboratorioAnagraficaAttrezzature,
    LaboratorioAttrezzature,
    LaboratorioDatiBase,
    LaboratorioServizi,
)

from addressbook.models import Personale
from addressbook.utils import add_email_addresses
from django.contrib.auth import get_user_model

logger = logging.getLogger(__name__)

# Campi da non esportare mai (dati personali sensibili)
EXCLUDED_FIELDS = {"cod_fis", "taxpayer_id"}
MAX_DEPTH = 2  # profondità di espansione delle FK in avanti
FIELD_WHITELIST = {
    Personale: {"matricola", "id_ab", "nome", "cognome", "middle_name"},
}
# tabelle "nipoti" del laboratorio da esportare dentro la riga del padre,
# ovunque quel modello compaia nello snapshot:
# {modello: ((nome della relazione inversa, profondita' delle FK), ...)}
NESTED_RELATIONS = {
    # attrezzatura -> rischi -> tipo di rischio
    LaboratorioAttrezzature: (("rischi", MAX_DEPTH),),
    # scheda -> progetto -> fondo -> contesto del fondo; scheda -> manutenzioni
    LaboratorioAnagraficaAttrezzature: (("progetti", 3), ("manutenzioni", MAX_DEPTH)),
    # servizio -> accreditamenti -> tipo di accreditamento
    LaboratorioServizi: (("accreditamenti", MAX_DEPTH),),
}
# relazioni inverse del laboratorio da non esportare: le schede delle
# attrezzature di cui il laboratorio e' responsabile sono gia' nelle
# attrezzature assegnate (laboratorioattrezzature_set)
EXCLUDED_RELATIONS = {"attrezzature_responsabile"}


@lru_cache(maxsize=None)
def _missing_fields(model):
    """Nomi dei campi del modello la cui colonna non esiste nel DB."""
    try:
        with connection.cursor() as cursor:
            desc = connection.introspection.get_table_description(
                cursor, model._meta.db_table
            )
        existing = {c.name.lower() for c in desc}
    except Exception:  # pragma: no cover
        return ()
    if not existing:
        return ()
    missing = tuple(
        f.name for f in model._meta.concrete_fields if f.column.lower() not in existing
    )
    if missing:
        logger.warning(
            "Colonne mancanti nel DB per %s: %s", model.__name__, ", ".join(missing)
        )
    return missing


# Campi in piu' da caricare (non esportati) per i modelli in whitelist
EXTRA_LOADED_FIELDS = {
    Personale: {"cod_fis"},  # serve per snapshot_email
}


def _manager(model):
    """Queryset che non seleziona le colonne inesistenti.
    Per i modelli in whitelist carica solo i campi necessari: per Personale
    evita DT_INS/DT_MOD, che nel DB sono DATE ma nel modello DateTimeField."""
    allowed = FIELD_WHITELIST.get(model)
    if allowed is not None:
        return model._default_manager.only(
            *(allowed | EXTRA_LOADED_FIELDS.get(model, set()))
        )
    return model._default_manager.defer(*_missing_fields(model))


USER_MODEL = get_user_model()


def _serialize(obj, depth=MAX_DEPTH, skip=()):
    """Dizionario con i campi concreti; le FK vengono espanse fino a `depth`.
    skip: campi da non esportare (es. la FK verso la riga padre)."""
    if isinstance(obj, USER_MODEL):
        return {"id": obj.pk}
    data = {}
    missing = set(_missing_fields(type(obj)))
    allowed = FIELD_WHITELIST.get(type(obj))
    for f in obj._meta.concrete_fields:
        if f.name in EXCLUDED_FIELDS or f.name in missing or f.name in skip:
            continue
        if allowed is not None and f.name not in allowed:
            continue
        if f.is_relation:
            raw = getattr(obj, f.attname)
            if raw is None:
                data[f.name] = None
            elif (
                depth > 0
                and f.related_model is not LaboratorioDatiBase
                and f.related_model is not USER_MODEL
            ):
                related = (
                    _manager(f.related_model)
                    .filter(**{f.target_field.name: raw})
                    .first()
                )
                data[f.name] = _serialize(related, depth - 1) if related else raw
            else:
                data[f.name] = raw  # solo id (anche per FK verso il laboratorio)
        elif isinstance(f, models.FileField):
            value = f.value_from_object(obj)
            data[f.name] = value.name if value else None  # percorso salvato nel DB
        else:
            data[f.name] = f.value_from_object(obj)

    if allowed is None:
        for f in obj._meta.many_to_many:
            data[f.name] = list(getattr(obj, f.name).values_list("pk", flat=True))
    if isinstance(obj, Personale):
        data["snapshot_email"] = add_email_addresses(obj.cod_fis)
    for name, nested_depth in NESTED_RELATIONS.get(type(obj), ()):
        rel = obj._meta.get_field(name)
        qs = _manager(rel.related_model).filter(**{rel.field.name: obj}).order_by("pk")
        # la FK verso il padre non si esporta: e' la riga che li contiene
        data[name] = [_serialize(o, nested_depth, skip=(rel.field.name,)) for o in qs]
    return data


def laboratory_full_dict(lab_id):
    lab = _manager(LaboratorioDatiBase).get(pk=lab_id)
    data = _serialize(lab)

    # relazioni inverse (tabelle figlie che puntano al laboratorio)
    for rel in lab._meta.related_objects:
        accessor = rel.get_accessor_name()
        if accessor in EXCLUDED_RELATIONS:
            continue
        qs = _manager(rel.related_model).filter(**{rel.field.name: lab}).order_by("pk")
        if rel.one_to_many:
            data[accessor] = [_serialize(o) for o in qs]
        elif rel.one_to_one:
            o = qs.first()
            data[accessor] = _serialize(o) if o else None
    return data


class _Encoder(DjangoJSONEncoder):
    """DjangoJSONEncoder + fallback per tipi non standard (file, bytes, ecc.)."""

    def default(self, o):
        if hasattr(o, "name") and hasattr(o, "storage"):  # FieldFile
            return o.name or None
        if isinstance(o, (bytes, bytearray, memoryview)):
            return bytes(o).decode("utf-8", errors="replace")
        try:
            return super().default(o)
        except TypeError:
            return str(o)


def laboratory_full_json(lab_id, indent=2):
    return json.dumps(
        laboratory_full_dict(lab_id),
        cls=_Encoder,  # date, datetime, Decimal, file, bytes
        indent=indent,
        ensure_ascii=False,
    )

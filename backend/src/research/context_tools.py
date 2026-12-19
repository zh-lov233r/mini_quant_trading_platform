"""Turn-bound reference tools; no arbitrary paths or model execution permissions."""
import base64
from pathlib import Path
from copy import deepcopy
from pydantic import Field
from src.research import context_service as context, context_files as files, service as research
from src.research.context_schemas import ContextReference
from src.research.schemas import StrictModel


class ContextImage(StrictModel):
    reference: ContextReference
    page: int = Field(ge=1)


def image(db, payload):
    turn = context.active_turn(db)
    ref = context.reference(payload.reference)
    frozen = context._allowed(db, turn, ref)
    if ref['kind'] != 'file' or payload.page not in ref.get('pages', []):
        raise research.ResearchError('image_not_selected', 'Only the user-selected image pages may be read', 403)
    scope = context.scope_for_turn(db, turn)
    item = files.validate_file_reference(db, frozen, scope)
    path = files.page_image(item, payload.page)
    manifest = deepcopy(turn.context_manifest)
    read = {'file_id': ref['id'], 'page': payload.page}
    reads = manifest.setdefault('context_image_reads', [])
    if read not in reads:
        if len(reads) >= 8: raise research.ResearchError('too_many_images', 'At most eight image pages can be read per turn', 422)
        reads.append(read)
    turn.context_manifest = manifest
    return {'reference': ref, 'page': payload.page, 'source': 'user_provided',
        '_research_image': {'data': base64.b64encode(Path(path).read_bytes()).decode('ascii'), 'mimeType': 'image/png'}}


def input_images(db, turn, model):
    value = turn.context_manifest.get('research_context')
    if not value: return []
    scope = context.scope_for_turn(db, turn)
    images = files.image_paths(db, value['references'], scope)
    if images and model.get('inputModalities') is not None and 'image' not in model['inputModalities']:
        raise research.ResearchError('model_image_unsupported', 'The selected model does not accept images; change the model or selected pages', 422)
    manifest = deepcopy(turn.context_manifest)
    manifest['context_image_reads'] = [
        {'file_id': item['file_id'], 'page': item['page']} for item in images]
    turn.context_manifest = manifest
    return [{'type': 'localImage', 'path': str(item['path'])} for item in images]

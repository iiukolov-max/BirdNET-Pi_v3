"""Official BirdNET V3 model names and 12K taxonomy."""
import csv
from pathlib import Path

PREVIEW = 'BirdNET+_V3.0-preview3.1_Global_11K_FP16_pruned'
GLOBAL_12K = 'BirdNET+_V3.0_Global_12K_FP16_pruned'
ACOUSTIC_V3 = (PREVIEW, GLOBAL_12K)
LABELS_12K = 'BirdNET+_V3.0_Global_12K_Labels.csv'
GEO_305 = 'BirdNET+_Geomodel_V3.0.5_Global_14K'


def labels_12k(model_dir, language=None):
    """Read labels in tensor order, keyed by the stable official BirdNET IDs."""
    labels = {}
    with (Path(model_dir) / LABELS_12K).open(encoding='utf-8-sig', newline='') as source:
        for index, row in enumerate(csv.DictReader(source)):
            birdnet_id = row['birdnet_id']
            if int(row['ix']) != index or not birdnet_id or birdnet_id in labels:
                raise ValueError('Unexpected Global 12K label order or BirdNET ID')
            sci_name = row['scientific_name']
            labels[birdnet_id] = (sci_name if language is None else
                                  (sci_name, row.get('common_name_' + language) or row['common_name']))
    if len(labels) != 11725:
        raise ValueError('Unexpected Global 12K label count')
    return labels

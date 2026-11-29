import logging
import math
import operator
import os
import json
import csv
import subprocess
import sys

import numpy as np

from .helpers import get_settings, get_model_labels, MODEL_PATH
from .v3_taxonomy import GLOBAL_12K, GEO_305, labels_12k

os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'
os.environ['CUDA_VISIBLE_DEVICES'] = ''
np.set_printoptions(legacy="1.21")

try:
    import tflite_runtime.interpreter as tflite
except ImportError:
    from tensorflow import lite as tflite

log = logging.getLogger(__name__)
GEO_CACHE_WORKER = os.path.join(os.path.dirname(__file__), '..', 'v3_geo_cache.py')
GEO_V3_NAME = 'BirdNET+_Geomodel_V3.0.4_Global_14K'
GEO_V3_MODELS = {'v3.0.4': GEO_V3_NAME, 'v3.0.5': GEO_305}


def get_geo_v3_labels(mode='v3.0.4', acoustic_model=None):
    if mode == 'v3.0.5':
        path = os.path.join(MODEL_PATH, GEO_305 + '_Labels.csv')
        with open(path, encoding='utf-8-sig', newline='') as source:
            rows = [(row['birdnet_id'], row['scientific_name']) for row in csv.DictReader(source)]
        if len(rows) != 14057 or len({birdnet_id for birdnet_id, _ in rows}) != len(rows):
            raise ValueError('Unexpected Geomodel 3.0.5 taxonomy')
        if acoustic_model == GLOBAL_12K:
            acoustic = labels_12k(MODEL_PATH)
            return [acoustic.get(birdnet_id) for birdnet_id, _ in rows]
        return [name for _, name in rows]
    with open(os.path.join(MODEL_PATH, GEO_V3_NAME + '_Labels.txt'), encoding='utf-8') as source:
        rows = [line.rstrip('\n').split('\t') for line in source]
    if len(rows) != 14082 or any(len(row) != 3 for row in rows):
        raise ValueError('Geomodel V3 labels do not match the expected taxonomy')
    return [row[1] for row in rows]


def get_model(model=None):
    conf = get_settings()
    if model is None:
        model = conf['MODEL']

    if model == 'BirdNET_6K_GLOBAL_MODEL':
        return BirdNetV1(conf.getfloat('SENSITIVITY'))
    elif model == 'BirdNET_GLOBAL_6K_V2.4_Model_FP16':
        return BirdNetV2_4(conf.getfloat('SENSITIVITY'))
    elif model == 'BirdNET+_V3.0-preview3.1_Global_11K_FP16_pruned':
        return BirdNetV3Preview()
    elif model == GLOBAL_12K:
        return BirdNetV3Global12K()
    elif model == 'Perch_v2':
        return Perch()
    elif model == 'BirdNET-Go_classifier_20250916':
        return BirdNETGo20250916(conf.getfloat('SENSITIVITY'))


def get_meta_model(model=None, version=None):
    conf = get_settings()
    if model is None:
        model = conf['MODEL']
    if version is None:
        version = conf.getint('DATA_MODEL_VERSION')

    if model not in ['BirdNET_GLOBAL_6K_V2.4_Model_FP16', 'BirdNET-Go_classifier_20250916']:
        return None

    if version == 1:
        return MDataModel1(conf.getfloat('SF_THRESH'))
    elif version == 2:
        return MDataModel2(conf.getfloat('SF_THRESH'))


class Basemodel:
    chunk_duration = None
    sample_rate = None
    model_name = None
    _input_layer = 0
    _output_layer = 0

    def __init__(self):
        model_path = os.path.join(MODEL_PATH, f'{self.model_name}.tflite')
        self.interpreter = tflite.Interpreter(model_path)
        self.interpreter.allocate_tensors()
        input_details = self.interpreter.get_input_details()
        output_details = self.interpreter.get_output_details()

        self._input_layer_idx = input_details[self._input_layer]['index']
        self._output_layer_idx = output_details[self._output_layer]['index']

        self.labels = get_model_labels(self.model_name)

    def label(self, logits):
        p_labels = dict(zip(self.labels, logits))
        return sorted(p_labels.items(), key=operator.itemgetter(1), reverse=True)

    def predict(self, chunk):
        raise NotImplementedError

    def set_meta_data(self, lat, lon, week):
        pass

    def get_species_list(self):
        return []


class BirdNet(Basemodel):
    chunk_duration = 3
    sample_rate = 48000

    def __init__(self, sens):
        super().__init__()

        self._mdata_model = self._set_meta_model()

        self._sensitivity = max(0.5, min(1.0 - (sens - 1.0), 1.5))

    def scale(self, logits):
        return 1 / (1.0 + np.exp(-self._sensitivity * logits))

    def _set_meta_model(self):
        return None


class BirdNetV3Preview(Basemodel):
    model_name = 'BirdNET+_V3.0-preview3.1_Global_11K_FP16_pruned'
    sample_rate = 32000
    chunk_duration = 3

    def __init__(self):
        self.labels = get_model_labels(self.model_name)
        self._unique_labels = len(set(self.labels)) == len(self.labels)
        self._geo_mode = get_settings().get('GEO_MODEL', 'v3.0.5' if
                            os.path.isfile('/etc/birdnet/geomodel-v3.enabled') else 'legacy')
        if self._geo_mode not in ('off', 'legacy', *GEO_V3_MODELS):
            raise ValueError('Unknown GEO_MODEL setting')
        self._geomodel_v3 = self._geo_mode in GEO_V3_MODELS
        self._geo_labels = (get_geo_v3_labels(self._geo_mode, self.model_name) if self._geomodel_v3 else
                            get_model_labels('BirdNET_GLOBAL_6K_V2.4_Model_FP16'))
        self._unknown_species = set(self.labels) - set(self._geo_labels)
        conf = get_settings()
        self._geo_position = (conf.getfloat('LATITUDE'), conf.getfloat('LONGITUDE'))
        request = dict(lat=self._geo_position[0], lon=self._geo_position[1],
                       version=conf.getint('DATA_MODEL_VERSION'), geo_mode=self._geo_mode,
                       threshold=conf.getfloat('SF_THRESH'))
        # The worker exits before acoustic allocation, releasing all range-model
        # tensors and allocator arenas. Settings changes restart the analyzer.
        if self._geo_mode == 'off':
            self._geo_cache = {}
        else:
            result = subprocess.run([sys.executable, GEO_CACHE_WORKER], input=json.dumps(request),
                                    text=True, capture_output=True, timeout=180, check=True)
            self._geo_cache = json.loads(result.stdout)
        log.info('Geofilter: %s; labels=%d; matched=%d; unmatched retained=%d; threshold=%s',
                 GEO_V3_MODELS.get(self._geo_mode, self._geo_mode), len(self._geo_labels),
                 len(set(self.labels) & set(self._geo_labels)), len(self._unknown_species),
                 conf.getfloat('SF_THRESH'))
        self._geo_week = None
        threads = int(os.environ.get('BIRDNET_V3_THREADS', '2'))
        if threads not in (1, 2, 4):
            raise ValueError('BIRDNET_V3_THREADS must be 1, 2 or 4')
        log.info('V3 inference threads: %d', threads)
        from .v3_runtime import allocate, create
        path = os.path.join(MODEL_PATH, self.model_name + '.tflite')
        self.interpreter = (allocate(tflite.Interpreter, path, threads) if self.model_name == GLOBAL_12K
                            else create(tflite, path, threads))
        input_info = self.interpreter.get_input_details()[0]
        self._input_layer_idx = input_info['index']
        outputs = [d for d in self.interpreter.get_output_details()
                   if list(d['shape']) == [1, len(self.labels)]]
        if len(outputs) != 1:
            raise ValueError('V3 output does not match its versioned labels')
        self._output_layer_idx = outputs[0]['index']
        # Readiness requires a successful inference, not merely a running process.
        self.predict(np.random.default_rng(42).normal(0, 0.02, 96000).astype(np.float32))

    def _label_top(self, probabilities, count):
        count = max(0, min(int(count), len(self.labels)))
        if count == 0:
            return []
        if not self._unique_labels or count == len(self.labels):
            return self.label(probabilities)[:count]
        # Partition by value, then resolve boundary ties in original label order.
        # This preserves Python's stable full-sort results without sorting N items.
        cutoff = np.partition(probabilities, len(probabilities) - count)[len(probabilities) - count]
        higher = np.flatnonzero(probabilities > cutoff)
        equal = np.flatnonzero(probabilities == cutoff)[:count - len(higher)]
        indices = np.sort(np.concatenate((higher, equal)))
        indices = indices[np.argsort(-probabilities[indices], kind='stable')]
        return [(self.labels[i], probabilities[i]) for i in indices]

    def predict_top(self, chunk, count):
        return self.predict(chunk, top_k=count)

    def predict(self, chunk, top_k=None):
        chunk = np.asarray(chunk, dtype=np.float32)
        if chunk.shape != (96000,) or not np.isfinite(chunk).all():
            raise ValueError('Invalid V3 audio input')
        # The preview normalizer produces NaN for exact digital silence.
        if not np.any(chunk):
            labels = self.labels if top_k is None else self.labels[:max(0, int(top_k))]
            return [(name, 0.0) for name in labels]
        self.interpreter.set_tensor(self._input_layer_idx, chunk[np.newaxis, :])
        self.interpreter.invoke()
        # Consume a short-lived NumPy view of the output instead of copying it.
        # No view may survive into the next invoke/allocate call.
        probabilities = self.interpreter.tensor(self._output_layer_idx)()[0]
        if not np.isfinite(probabilities).all():
            raise ValueError('V3 returned non-finite probabilities')
        if top_k is None:
            return self.label(probabilities)
        return self._label_top(probabilities, top_k)

    def set_meta_data(self, lat, lon, week):
        if (lat, lon) != self._geo_position:
            raise ValueError('V3 geographic position changed; restart the analyzer')
        self._geo_week = str(week)
        if self._geo_mode == 'off':
            return
        if self._geo_week not in self._geo_cache:
            raise ValueError('Invalid geographic week')

    def get_species_list(self):
        if self._geo_mode == 'off':
            return []
        return list(({self._geo_labels[i] for i in self._geo_cache[self._geo_week]} - {None}) | self._unknown_species)


class BirdNetV3Global12K(BirdNetV3Preview):
    model_name = GLOBAL_12K


class BirdNetV1(BirdNet):
    model_name = 'BirdNET_6K_GLOBAL_MODEL'

    def __init__(self, sens):
        super().__init__(sens)
        self._mdata = None
        self._mdata_params = None

    def _set_meta_model(self):
        input_details = self.interpreter.get_input_details()
        return input_details[1]['index']

    def predict(self, chunk):
        self.interpreter.set_tensor(self._input_layer_idx, np.array(chunk, dtype='float32')[np.newaxis, :])
        self.interpreter.set_tensor(self._mdata_model, np.array(self._mdata, dtype='float32'))

        self.interpreter.invoke()
        logits = self.interpreter.get_tensor(self._output_layer_idx)[0]

        return self.label(self.scale(logits))

    def _convert_metadata(self, m):
        # Convert week to cosine
        if 1 <= m[2] <= 48:
            m[2] = math.cos(math.radians(m[2] * 7.5)) + 1
        else:
            m[2] = -1

        # Add binary mask
        mask = np.ones((3,))
        if m[0] == -1 or m[1] == -1:
            mask = np.zeros((3,))
        if m[2] == -1:
            mask[2] = 0.0

        return np.concatenate([m, mask])

    def set_meta_data(self, lat, lon, week):
        if self._mdata_params != [lat, lon, week]:
            self._mdata_params = [lat, lon, week]
            # Convert and prepare metadata
            mdata = self._convert_metadata(np.array([lat, lon, week]))
            self._mdata = np.expand_dims(mdata, 0)


class BirdNetV2_4(BirdNet):
    model_name = 'BirdNET_GLOBAL_6K_V2.4_Model_FP16'

    def _set_meta_model(self):
        return get_meta_model()

    def predict(self, chunk):
        self.interpreter.set_tensor(self._input_layer_idx, np.array(chunk, dtype='float32')[np.newaxis, :])

        self.interpreter.invoke()
        logits = self.interpreter.get_tensor(self._output_layer_idx)[0]

        return self.label(self.scale(logits))

    def set_meta_data(self, lat, lon, week):
        self._mdata_model.set_meta_data(lat, lon, week)

    def get_species_list(self):
        return self._mdata_model.get_species_list(self.labels)


class Perch(Basemodel):
    chunk_duration = 5
    sample_rate = 32000
    model_name = 'Perch_v2'
    _output_layer = 3

    def predict(self, chunk):
        self.interpreter.set_tensor(self._input_layer_idx, np.array(chunk, dtype='float32')[np.newaxis, :])

        self.interpreter.invoke()
        logits = self.interpreter.get_tensor(self._output_layer_idx)[0]

        exp_x = np.exp(logits - np.max(logits))  # Stabilizing to prevent overflow
        return self.label(exp_x / np.sum(exp_x))


class BirdNETGo20250916(BirdNetV2_4):
    model_name = 'BirdNET-Go_classifier_20250916'


class MDataModel:
    model_name = None

    def __init__(self, sf_thresh):
        model_path = os.path.join(MODEL_PATH, f'{self.model_name}.tflite')
        self.interpreter = tflite.Interpreter(model_path)
        self.interpreter.allocate_tensors()
        input_details = self.interpreter.get_input_details()
        output_details = self.interpreter.get_output_details()

        self._input_layer_idx = input_details[0]['index']
        self._output_layer_idx = output_details[0]['index']
        self._sf_thresh = sf_thresh

        self._mdata_params = None
        self._mdata = None

    def set_meta_data(self, lat, lon, week):
        if self._mdata_params != (lat, lon, week):
            self._mdata = None
        self._mdata_params = (lat, lon, week)

    def get_species_list_details(self, labels):
        if self._mdata is None:
            lat, lon, week = self._mdata_params
            sample = np.expand_dims(np.array([lat, lon, week], dtype='float32'), 0)

            # Run inference
            self.interpreter.set_tensor(self._input_layer_idx, sample)
            self.interpreter.invoke()

            l_filter = self.interpreter.get_tensor(self._output_layer_idx)[0]

            # Apply threshold
            l_filter = np.where(l_filter >= float(self._sf_thresh), l_filter, 0)

            # Zip with labels
            l_filter = list(zip(l_filter, labels))

            # Sort by filter value
            l_filter = sorted(l_filter, key=lambda x: x[0], reverse=True)

            self._mdata = [s for s in l_filter if s[0] >= self._sf_thresh]

        return self._mdata

    def get_species_list(self, labels):
        l_filter = self.get_species_list_details(labels)
        return [s[1].split('_')[0] for s in l_filter]


class MDataModel1(MDataModel):
    model_name = 'BirdNET_GLOBAL_6K_V2.4_MData_Model_FP16'


class MDataModel2(MDataModel):
    model_name = 'BirdNET_GLOBAL_6K_V2.4_MData_Model_V2_FP16'

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd


def cluster_resample(
    data: pd.DataFrame,
    cluster: str,
    rng: np.random.Generator,
    *,
    id_columns: Iterable[str] = (),
) -> pd.DataFrame:
    """按 cluster 有放回抽样，并为重复抽中的面板实体生成唯一标识。"""

    clusters = data[cluster].drop_duplicates().to_numpy()
    if len(clusters) < 2:
        raise ValueError("聚类 bootstrap 至少需要两个聚类")

    sampled = rng.choice(clusters, size=len(clusters), replace=True)
    grouped_indices = data.groupby(cluster, sort=False, observed=True).indices
    row_chunks: list[np.ndarray] = []
    label_chunks: list[np.ndarray] = []
    unique_id_columns = tuple(dict.fromkeys(id_columns))
    for draw, cluster_value in enumerate(sampled):
        positions = np.asarray(grouped_indices[cluster_value], dtype=int)
        row_chunks.append(positions)
        label_chunks.append(np.full(len(positions), f"boot_{draw}", dtype=object))

    sampled_rows = data.iloc[np.concatenate(row_chunks)].copy().reset_index(drop=True)
    labels = np.concatenate(label_chunks)
    sampled_rows[cluster] = labels
    for column in unique_id_columns:
        if column == cluster:
            continue
        sampled_rows[column] = labels + ":" + sampled_rows[column].astype(str)
    return sampled_rows


__all__ = ["cluster_resample"]

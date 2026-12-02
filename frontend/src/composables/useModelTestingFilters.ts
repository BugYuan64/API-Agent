/** 大模型测试矩阵的多维筛选、分类计数、概览统计与批量勾选组合式函数。 */
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import type { ModelCategory, ModelProfile } from '@/api/types'
import {
  CATEGORY_LABELS,
  computeModelStats,
  matchesAvailability,
  matchesInputModality,
  matchesOutputModality,
  matchesTool,
  type ModelCategoryTab,
} from '@/lib/modelTesting'
import type {
  AvailabilityFilter,
  InputModalityFilter,
  OutputModalityFilter,
  ToolFilter,
} from '@/stores/modelTestingWorkbench'

export interface UseModelTestingFiltersOptions {
  models: Ref<ModelProfile[]>
  selectedIds: Ref<string[]>
  isReadOnlyReplay: ComputedRef<boolean>
  initial?: {
    searchQuery?: string
    categoryFilter?: 'all' | ModelCategory
    availabilityFilter?: AvailabilityFilter
    toolFilter?: ToolFilter
    inputModalityFilter?: InputModalityFilter
    outputModalityFilter?: OutputModalityFilter
  }
}

/** 管理模型矩阵的搜索词、类型/可用性/工具/输入输出模态筛选与当前页批量勾选。 */
export function useModelTestingFilters(options: UseModelTestingFiltersOptions) {
  const { models, selectedIds, isReadOnlyReplay, initial } = options

  const searchQuery = ref(initial?.searchQuery ?? '')
  const categoryFilter = ref<'all' | ModelCategory>(initial?.categoryFilter ?? 'all')
  const availabilityFilter = ref<AvailabilityFilter>(initial?.availabilityFilter ?? 'all')
  const toolFilter = ref<ToolFilter>(initial?.toolFilter ?? 'all')
  const inputModalityFilter = ref<InputModalityFilter>(initial?.inputModalityFilter ?? 'all')
  const outputModalityFilter = ref<OutputModalityFilter>(initial?.outputModalityFilter ?? 'all')

  const categoryTabs = computed<ModelCategoryTab[]>(() => {
    const counts = new Map<ModelCategory, number>()
    for (const item of models.value) {
      counts.set(item.model_type, (counts.get(item.model_type) ?? 0) + 1)
    }
    const tabs: ModelCategoryTab[] = [{ key: 'all', label: '全部', count: models.value.length }]
    for (const key of Object.keys(CATEGORY_LABELS) as ModelCategory[]) {
      const count = counts.get(key) ?? 0
      if (count > 0) {
        tabs.push({ key, label: CATEGORY_LABELS[key], count })
      }
    }
    return tabs
  })

  const hasActiveFilters = computed(() =>
    Boolean(
      categoryFilter.value !== 'all'
        || availabilityFilter.value !== 'all'
        || toolFilter.value !== 'all'
        || inputModalityFilter.value !== 'all'
        || outputModalityFilter.value !== 'all'
        || searchQuery.value.trim(),
    ),
  )

  const filteredModels = computed(() => {
    const keyword = searchQuery.value.trim().toLowerCase()
    return models.value.filter((item) => {
      if (categoryFilter.value !== 'all' && item.model_type !== categoryFilter.value) return false
      if (!matchesAvailability(item, availabilityFilter.value)) return false
      if (!matchesTool(item, toolFilter.value)) return false
      if (!matchesInputModality(item, inputModalityFilter.value)) return false
      if (!matchesOutputModality(item, outputModalityFilter.value)) return false
      if (
        keyword
        && !item.id.toLowerCase().includes(keyword)
        && !(item.owned_by ?? '').toLowerCase().includes(keyword)
      ) {
        return false
      }
      return true
    })
  })

  const stats = computed(() => computeModelStats(models.value))

  const selectedIdSet = computed(() => new Set(selectedIds.value))

  const allFilteredSelected = computed(
    () =>
      filteredModels.value.length > 0
      && filteredModels.value.every((item) => selectedIdSet.value.has(item.id)),
  )

  /** 重置右侧响应结果的全部筛选条件，不影响模型列表与左侧输入。 */
  function resetFilters(): void {
    categoryFilter.value = 'all'
    availabilityFilter.value = 'all'
    toolFilter.value = 'all'
    inputModalityFilter.value = 'all'
    outputModalityFilter.value = 'all'
    searchQuery.value = ''
  }

  function toggleSelection(id: string): void {
    if (isReadOnlyReplay.value) return
    if (selectedIds.value.includes(id)) {
      selectedIds.value = selectedIds.value.filter((item) => item !== id)
    } else {
      selectedIds.value = [...selectedIds.value, id]
    }
  }

  function toggleSelectAllFiltered(): void {
    if (isReadOnlyReplay.value) return
    const ids = filteredModels.value.map((item) => item.id)
    if (!ids.length) return
    if (allFilteredSelected.value) {
      const set = new Set(ids)
      selectedIds.value = selectedIds.value.filter((id) => !set.has(id))
    } else {
      selectedIds.value = Array.from(new Set([...selectedIds.value, ...ids]))
    }
  }

  return {
    searchQuery,
    categoryFilter,
    availabilityFilter,
    toolFilter,
    inputModalityFilter,
    outputModalityFilter,
    categoryTabs,
    hasActiveFilters,
    filteredModels,
    stats,
    selectedIdSet,
    allFilteredSelected,
    resetFilters,
    toggleSelection,
    toggleSelectAllFiltered,
  }
}

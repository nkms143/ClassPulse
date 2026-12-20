import type { InstituteType } from '../types/api';

export interface Terminology {
  isSchool: boolean;
  batch: string;
  batches: string;
  supervisor: string;
  supervisors: string;
  modeLabel: string;
}

export function getTerms(instituteType?: InstituteType | null): Terminology {
  const isSchool = instituteType === 'school';
  return isSchool
    ? {
        isSchool: true,
        batch: 'Class & Section',
        batches: 'Classes & Sections',
        supervisor: 'Class Teacher',
        supervisors: 'Class Teachers',
        modeLabel: 'School Mode',
      }
    : {
        isSchool: false,
        batch: 'Batch',
        batches: 'Batches',
        supervisor: 'Class Supervisor',
        supervisors: 'Class Supervisors',
        modeLabel: 'Tuition Mode',
      };
}

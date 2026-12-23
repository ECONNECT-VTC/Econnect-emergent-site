import { useMemo, useState } from 'react';
import { Calendar as CalendarIcon, Clock } from '@phosphor-icons/react';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

const startOfToday = () => {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return today;
};

const formatBookingDate = (value) => {
  if (!value) return '';
  const day = String(value.getDate()).padStart(2, '0');
  const month = String(value.getMonth() + 1).padStart(2, '0');
  return `${day}/${month}/${value.getFullYear()}`;
};

export function BookingDatePicker({
  value,
  onChange,
  placeholder = 'Choisir une date',
  testId,
  className = '',
  disabled = false,
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          disabled={disabled}
          className={`booking-picker-trigger w-full justify-start text-left ${className}`}
          data-testid={testId}
        >
          <CalendarIcon size={18} className="mr-2 shrink-0 text-[#D4AF37]" />
          <span>{value ? formatBookingDate(value) : placeholder}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        sideOffset={8}
        className="w-auto max-w-[calc(100vw-1rem)] rounded-2xl border border-[#D4AF37]/30 bg-[#111] p-0 text-white shadow-2xl"
      >
        <Calendar
          mode="single"
          selected={value || undefined}
          onSelect={(selected) => {
            if (!selected) return;
            onChange?.(selected);
            setOpen(false);
          }}
          disabled={{ before: startOfToday() }}
          className="bg-[#111]"
          classNames={{
            caption_label: 'font-sans text-sm font-semibold text-white',
            head_cell: 'w-9 font-sans text-[0.7rem] font-medium text-[#A1A1AA]',
            cell: 'relative p-0 text-center text-sm',
            day: 'h-9 w-9 p-0 font-sans text-white hover:bg-[#D4AF37]/15 hover:text-[#F3D67A]',
          }}
          initialFocus
        />
        <div className="border-t border-white/10 px-4 py-3 text-xs text-[#A1A1AA]">
          Sélectionnez une date pour continuer.
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function BookingTimePicker({
  value,
  onChange,
  testId,
  className = '',
  disabled = false,
}) {
  const [hour = '', minute = ''] = useMemo(
    () => String(value || '').split(':'),
    [value],
  );
  const hours = useMemo(
    () => Array.from({ length: 24 }, (_, index) => String(index).padStart(2, '0')),
    [],
  );
  const minutes = ['00', '15', '30', '45'];
  const update = (nextHour, nextMinute) => {
    if (nextHour === '' || nextMinute === '') return;
    onChange?.(`${nextHour}:${nextMinute}`);
  };

  return (
    <div
      className={`booking-time-picker grid grid-cols-[1fr_auto_1fr] items-center gap-2 ${className}`}
      data-testid={testId}
    >
      <Select value={hour} onValueChange={(next) => update(next, minute || '00')} disabled={disabled}>
        <SelectTrigger aria-label="Heure" className="booking-picker-trigger justify-center">
          <Clock size={16} className="mr-2 text-[#D4AF37]" />
          <SelectValue placeholder="Heure" />
        </SelectTrigger>
        <SelectContent className="booking-picker-content max-h-64">
          {hours.map((option) => <SelectItem key={option} value={option}>{option}</SelectItem>)}
        </SelectContent>
      </Select>
      <span className="text-lg font-semibold text-[#D4AF37]">:</span>
      <Select value={minute} onValueChange={(next) => update(hour || '00', next)} disabled={disabled}>
        <SelectTrigger aria-label="Minutes" className="booking-picker-trigger justify-center">
          <SelectValue placeholder="Min." />
        </SelectTrigger>
        <SelectContent className="booking-picker-content">
          {minutes.map((option) => <SelectItem key={option} value={option}>{option}</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );
}

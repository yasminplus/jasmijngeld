import { type Control, type FieldPath, type FieldValues } from 'react-hook-form';

import { FormControl, FormField, FormItem, FormLabel, FormMessage } from '@/components/ui/form';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';

interface InputFieldProps<TFieldValues extends FieldValues> {
  name: FieldPath<TFieldValues>,
  control: Control<TFieldValues>,
  label?: string,
  required?: boolean,
  type?: string,
  placeholder?: string,
  readonly?: boolean,
  className?: string
}

export function InputField<TFieldValues extends FieldValues>({
  name,
  control,
  label = '',
  required = false,
  type = 'text',
  placeholder = '',
  readonly = false,
  className = ''
}: InputFieldProps<TFieldValues>) {

  return (
    <>
      <FormField
        control={control}
        name={name}
        render={ ({ field }) => (
          <FormItem className='text-left'>
            {label &&
              <FormLabel>
                {label}
                {required && <span className="text-destructive"> *</span>}
              </FormLabel>
            }
            <FormControl>
              <Input
                {...field}
                value={field.value || ""}
                type={type}
                placeholder={placeholder}
                readOnly={readonly}
                className={cn(readonly && 'opacity-65', className)}
              />
            </FormControl>
            <FormMessage />
          </FormItem>
        )}
      />
    </>
  )
}